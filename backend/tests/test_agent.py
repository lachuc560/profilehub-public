"""Agent lifecycle regressions from REVIEW_V4_FOLLOWUP §3 (V4-01/V4-02).

Real Postgres coordinator; the container layer is an in-memory fake whose
create/start can be held mid-flight, so a stop can be made to arrive exactly
before or after container creation. The S1.6 spike repeats the important
cases with real Docker containers.
"""

from __future__ import annotations

import contextlib
import json
import os
import subprocess
import threading
import time
import uuid

import psycopg
import pytest
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from profilehub.agent import docker as D
from profilehub.agent.clock import ClockMap, now_s
from profilehub.agent.docker import ContainerState
from profilehub.agent.fencing import Agent
from profilehub.agent.journal import AgentAlreadyRunning, Journal
from profilehub.coordinator import core

pytestmark = pytest.mark.db
BUILD = "camoufox@156.0.1-beta.36+a1"


class FakeDocker:
    """Containers in memory. `hold_create` / `hold_start` pause those calls."""

    def __init__(self) -> None:
        self.containers: dict[str, str] = {}  # name -> created | running | exited
        self.log: list[str] = []
        self.hold_create = threading.Event()
        self.hold_start = threading.Event()
        self.create_entered = threading.Event()
        self.start_entered = threading.Event()
        self.inspect_answer: ContainerState | None = None  # force e.g. UNKNOWN
        self.remove_answer: str | None = None
        self.push_delay_s = 0.0
        self.pushes: list[dict] = []
        self.lock = threading.Lock()
        self.kept: list[str] = []  # finish(keep_volume=True): the session volume survives

    def finish(self, runtime_id, keep_volume: bool = False) -> None:
        if keep_volume:
            self.kept.append(str(runtime_id))

    def create(self, h) -> None:
        self.create_entered.set()
        self.log.append("create_called")
        if self.hold_create.is_set():
            self.release_create = threading.Event()
            self.release_create.wait(10)
        with self.lock:
            self.containers[h.name] = "created"
        self.log.append("container_created")

    def start(self, h, grant) -> bool:
        self.start_entered.set()
        self.log.append("start_called")
        with self.lock:
            if self.containers.get(h.name) != "created":
                self.log.append("start_failed_no_container")
                return False
            self.containers[h.name] = "running"
        self.log.append("container_running")
        if self.hold_start.is_set():
            self.release_start = threading.Event()
            self.release_start.wait(10)
        with self.lock:
            return self.containers.get(h.name) == "running"

    def push_grant(self, h, grant) -> bool:
        if self.push_delay_s:
            time.sleep(self.push_delay_s)
        self.pushes.append(grant)
        return True

    def inspect(self, name: str) -> ContainerState:
        if self.inspect_answer is not None:
            return self.inspect_answer
        with self.lock:
            st = self.containers.get(name)
        return {None: ContainerState.ABSENT, "running": ContainerState.RUNNING}.get(st, ContainerState.STOPPED)

    def kill(self, name: str) -> str:
        with self.lock:
            if name not in self.containers:
                return "absent"
            self.containers[name] = "exited"
        self.log.append("container_killed")
        return "killed"

    def remove(self, name: str) -> str:
        if self.remove_answer is not None:
            return self.remove_answer
        with self.lock:
            existed = self.containers.pop(name, None) is not None
        if existed:
            self.log.append("container_removed")
        return "removed" if existed else "absent"

    def list_managed(self, worker_id: str) -> list[tuple[str, str]]:
        with self.lock:
            return [(n, n.removeprefix("ph-rt-")) for n in self.containers]


@pytest.fixture(scope="module")
def tx(database):
    url = database["url"]

    @contextlib.contextmanager
    def _tx():
        with psycopg.connect(url, row_factory=dict_row) as conn, conn.transaction():
            yield conn

    return _tx


def ready_profile(tx, ws) -> uuid.UUID:
    with tx() as c:
        pid = c.execute(
            """INSERT INTO browser_profile (workspace_id, name, engine, engine_build_id, target_os, identity_request,
                   lifecycle_state, pending_operation) VALUES (%s, %s, 'camoufox', %s, 'windows', %s, 'maintenance', 'initial')
               RETURNING id""", (ws, f"ag-{uuid.uuid4().hex[:8]}", BUILD, Jsonb({}))).fetchone()["id"]
    with tx() as c:
        op, _ = core.begin_maintenance(c, pid, "initial")
        core.register_snapshot(c, op, uuid.uuid4(), fmt="initial-empty/v1", engine="camoufox", engine_build_id=BUILD,
                               object_key=None, ciphertext_sha256="0" * 64, size=0, envelope={}, status="uploaded")
    with tx() as c:
        core.commit(c, op)
    return pid


def make_agent(tx, tmp_path, fake, worker="w-agent", journal_dir=None, **kw) -> Agent:
    clock = ClockMap(lambda: (now_s(), "boot-A"), samples=1)
    agent = Agent(tx, worker, "boot-A", backend=fake, journal=Journal(journal_dir or tmp_path / "journal"),
                  clock=clock, margin_s=kw.pop("margin_s", 4.0), renew_every_s=kw.pop("renew_every_s", 1.0),
                  settle_timeout_s=kw.pop("settle_timeout_s", 10.0))
    agent.register("dev", "arm64")
    with tx() as c:
        core.mark_reconciled(c, worker, "boot-A", agent.instance)
    return agent


def acquire(tx, pid, worker="w-agent") -> core.Grant:
    with tx() as c:
        return core.acquire_runtime(c, pid, worker)


def runtime_row(tx, rid) -> dict:
    with tx() as c:
        return c.execute("SELECT * FROM runtime WHERE id = %s", (rid,)).fetchone()


def test_stop_during_create_waits_for_it_then_removes_before_any_proof(tx, database, tmp_path):
    fake = FakeDocker()
    fake.hold_create.set()
    agent = make_agent(tx, tmp_path, fake)
    pid = ready_profile(tx, database["workspace_id"])
    g = acquire(tx, pid)
    t = threading.Thread(target=agent.start, args=(g,), daemon=True)
    t.start()
    assert fake.create_entered.wait(5)
    result: dict = {}
    s = threading.Thread(target=lambda: result.update(r=agent.stop(g.runtime_id)), daemon=True)
    s.start()
    time.sleep(0.5)
    assert "r" not in result  # no proof while the create is in flight
    assert runtime_row(tx, g.runtime_id)["stop_confirmed_at"] is None
    fake.release_create.set()
    s.join(10)
    t.join(10)
    r = result["r"]
    assert r.withheld is None and r.evidence["never_created"] is False and r.evidence["never_started"] is True
    # The container was created, never started, removed, and only then proven gone.
    assert fake.log == ["create_called", "container_created", "container_removed"]
    assert fake.containers == {}
    assert r.state == "ready"  # it never ran, so the profile data was never touched


def test_stop_during_start_removes_the_container_and_no_browser_follows_the_proof(tx, database, tmp_path):
    fake = FakeDocker()
    fake.hold_start.set()
    agent = make_agent(tx, tmp_path, fake)
    pid = ready_profile(tx, database["workspace_id"])
    g = acquire(tx, pid)
    t = threading.Thread(target=agent.start, args=(g,), daemon=True)
    t.start()
    assert fake.start_entered.wait(5)
    r = agent.stop(g.runtime_id)
    proof_index = len(fake.log)
    fake.release_start.set()
    t.join(10)
    assert r.withheld is None and fake.containers == {}
    assert "container_removed" in fake.log[:proof_index]
    assert "container_running" not in fake.log[proof_index:]  # nothing came alive after the proof
    assert r.evidence["never_started"] is False
    assert r.state == "recovery_required"  # it ran: data is not assumed clean


def test_stop_before_the_create_gate_means_never_created_and_ready(tx, database, tmp_path):
    fake = FakeDocker()
    agent = make_agent(tx, tmp_path, fake)
    agent.net.ack_delay_s = 1.0  # the first renewal is slow to come back
    pid = ready_profile(tx, database["workspace_id"])
    g = acquire(tx, pid)
    t = threading.Thread(target=agent.start, args=(g,), daemon=True)
    t.start()
    time.sleep(0.3)
    r = agent.stop(g.runtime_id)
    t.join(10)
    assert r.withheld is None and r.evidence["never_created"] is True
    assert fake.log == []  # the gate refused the create
    assert r.state == "ready"


def test_a_late_start_after_the_stop_never_creates(tx, database, tmp_path):
    fake = FakeDocker()
    agent = make_agent(tx, tmp_path, fake)
    pid = ready_profile(tx, database["workspace_id"])
    g = acquire(tx, pid)
    assert agent.stop(g.runtime_id).state == "ready"
    h = agent.start(g)
    assert h.revoked and fake.log == []


def test_agent_restart_on_the_same_boot_reconciles_a_live_container(tx, database, tmp_path):
    fake = FakeDocker()
    a = make_agent(tx, tmp_path, fake)
    pid = ready_profile(tx, database["workspace_id"])
    g = acquire(tx, pid)
    a.start(g)
    with tx() as c:
        core.activate(c, g.runtime_id, g.fencing_token)
    assert fake.containers == {a.container_name(g.runtime_id): "running"}
    a.shutdown()  # the agent process dies; the container lives on
    b = Agent(tx, "w-agent", "boot-A", backend=fake, journal=Journal(tmp_path / "journal"),
              clock=a.clock, margin_s=4.0, renew_every_s=1.0)
    b.register("dev", "arm64")
    other = ready_profile(tx, database["workspace_id"])
    with tx() as c, pytest.raises(core.CoordinatorError) as e:
        core.acquire_runtime(c, other, "w-agent")
    assert e.value.code == "worker_not_reconciled"
    # An empty registry is NOT a proof: a plain stop must look the container up.
    report = b.reconcile()
    assert report["removed"] == [a.container_name(g.runtime_id)] and fake.containers == {}
    assert report["proofs"] == {str(g.runtime_id): "recovery_required"} and not report["withheld"]
    assert runtime_row(tx, g.runtime_id)["stop_evidence"]["never_created"] is False


def test_docker_without_a_clear_answer_never_yields_a_proof(tx, database, tmp_path):
    fake = FakeDocker()
    agent = make_agent(tx, tmp_path, fake)
    pid = ready_profile(tx, database["workspace_id"])
    g = acquire(tx, pid)
    agent.start(g)
    fake.inspect_answer = ContainerState.UNKNOWN
    assert agent.stop(g.runtime_id).withheld == "docker_unknown"
    fake.inspect_answer = None
    fake.remove_answer = "error"
    agent.remove_confirm_s = 1.0
    assert agent.stop(g.runtime_id).withheld == "remove_failed"
    assert runtime_row(tx, g.runtime_id)["stop_confirmed_at"] is None
    fake.remove_answer = None
    assert agent.stop(g.runtime_id).withheld is None


def test_a_stuck_grant_push_never_delays_the_kill(tx, database, tmp_path, monkeypatch):
    monkeypatch.setattr(core, "RUNTIME_TTL_S", 3)
    fake = FakeDocker()
    agent = make_agent(tx, tmp_path, fake, margin_s=1.0, renew_every_s=0.5)
    pid = ready_profile(tx, database["workspace_id"])
    h = agent.start(acquire(tx, pid))
    time.sleep(1.2)  # renewals went through and their grants reached the runner
    fake.push_delay_s = 30.0  # from now on the exec into the runner hangs...
    agent.net.drop_requests = True  # ...and the coordinator is unreachable
    end = time.monotonic() + 10
    while h.fenced_reason is None and time.monotonic() < end:
        time.sleep(0.05)
    assert h.fenced_reason in ("deadline_passed", "runner_grant_lapsed")
    fenced = next(e for e in h.events if e["event"] == "fenced")
    assert 0 <= fenced["late_by_s"] < 0.5  # killed on time although a push is stuck for 30 s
    assert fake.containers[h.name] == "exited"


def test_grants_that_stop_reaching_the_runner_fence_at_the_runner_deadline(tx, database, tmp_path, monkeypatch):
    """A paused or wedged container: the coordinator still renews, but the
    runner's deadman will end it at the last deadline it received."""
    monkeypatch.setattr(core, "RUNTIME_TTL_S", 3)
    fake = FakeDocker()
    agent = make_agent(tx, tmp_path, fake, margin_s=1.0, renew_every_s=0.5)
    pid = ready_profile(tx, database["workspace_id"])
    fake_push = fake.push_grant
    fake.push_grant = lambda h, g: False  # every push fails
    h = agent.start(acquire(tx, pid))
    end = time.monotonic() + 10
    while h.fenced_reason is None and time.monotonic() < end:
        time.sleep(0.05)
    fake.push_grant = fake_push
    assert h.fenced_reason == "runner_grant_lapsed"
    assert sum(1 for e in h.events if e["event"] == "renewed") >= 2  # the lease itself was fine
    fenced = next(e for e in h.events if e["event"] == "fenced")
    assert 0 <= fenced["late_by_s"] < 0.5


def test_grant_payload_is_an_absolute_worker_deadline(tx, database, tmp_path):
    fake = FakeDocker()
    agent = make_agent(tx, tmp_path, fake)
    agent.clock = ClockMap(lambda: (now_s() + 1000.0, "boot-W"), samples=3)
    pid = ready_profile(tx, database["workspace_id"])
    h = agent.start(acquire(tx, pid))
    with h.lock:
        payload = agent.grant_payload(h)
    assert payload["boot_id"] == "boot-W" and payload["runtime_id"] == str(h.grant.runtime_id)
    assert h.deadline + 999.9 < payload["deadline"] <= h.deadline + 1000.0  # the lower-bound mapping errs early
    assert "valid_for_s" not in payload


def test_one_agent_per_journal(tmp_path):
    j = Journal(tmp_path / "j")
    with pytest.raises(AgentAlreadyRunning):
        Journal(tmp_path / "j")
    j.close()
    Journal(tmp_path / "j").close()


def test_clock_map_keeps_the_lower_bound():
    true_offset = 500.0

    def slow_read():
        time.sleep(0.02)
        w = now_s() + true_offset  # read in the middle of the round trip
        time.sleep(0.02)
        return w, "b"

    m = ClockMap(slow_read, samples=3)
    assert true_offset - 0.1 < m.offset <= true_offset


# --- docker primitives: only a definite answer counts ---------------------------------


@pytest.mark.parametrize("rc,out,err,expected", [
    (0, "running\n", "", ContainerState.RUNNING),
    (0, "paused\n", "", ContainerState.RUNNING),
    (0, "exited\n", "", ContainerState.STOPPED),
    (1, "", "Error: No such object: x", ContainerState.ABSENT),
    (1, "", "error: no such object: x", ContainerState.ABSENT),  # Docker 29 wording
    (1, "", "Cannot connect to the Docker daemon at unix:///var/run/docker.sock", ContainerState.UNKNOWN),
    (1, "", "permission denied while trying to connect", ContainerState.UNKNOWN),
])
def test_inspect_is_tri_state(monkeypatch, rc, out, err, expected):
    monkeypatch.setattr(D.subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(a, rc, out, err))
    assert D.DockerOps().inspect("x") is expected


def test_real_docker_cli_against_an_unreachable_daemon_is_unknown():
    ops = D.DockerOps(env={"DOCKER_HOST": "unix:///nonexistent/docker.sock"}, timeout_s=20)
    try:
        state = ops.inspect("anything")
    except FileNotFoundError:
        pytest.skip("docker CLI not installed")
    assert state is ContainerState.UNKNOWN
    assert ops.remove("anything") == "error" and ops.kill("anything") == "error"
    with pytest.raises(RuntimeError):
        ops.list_managed("w")


# --- REVIEW_V5 (V5-02 and journal ownership) ---------------------------------------------


@pytest.mark.parametrize("journal,docker_before,expect_never,expect_state", [
    (None, "running", False, "recovery_required"),  # missing journal + live container
    (None, "stopped", False, "recovery_required"),  # missing journal + container exited before activate
    ({"create_state": "created", "start_attempted": False}, "running", False, "recovery_required"),  # contradiction
    ({"create_state": "created", "start_attempted": False}, "stopped", True, "ready"),  # valid never-started
])
def test_never_started_needs_a_journal_entry_and_no_contradiction(tx, database, tmp_path, journal, docker_before,
                                                                 expect_never, expect_state):
    fake = FakeDocker()
    agent = make_agent(tx, tmp_path, fake)
    pid = ready_profile(tx, database["workspace_id"])
    g = acquire(tx, pid)
    with tx() as c:
        assert core.renew(c, g.runtime_id, g.fencing_token, "boot-A", 1).accepted  # a grant was given
    name = agent.container_name(g.runtime_id)
    fake.containers[name] = "running" if docker_before == "running" else "exited"
    if journal is not None:
        agent.journal.put(g.runtime_id, {"runtime_id": str(g.runtime_id), **journal})
    r = agent.stop(g.runtime_id)  # no live handle: as after an agent restart
    assert r.withheld is None and fake.containers == {}
    assert r.evidence["never_started"] is expect_never
    assert r.evidence["observed_running"] is (docker_before == "running")
    assert r.state == expect_state


def test_unknown_docker_never_resolves_anything(tx, database, tmp_path):
    fake = FakeDocker()
    agent = make_agent(tx, tmp_path, fake)
    pid = ready_profile(tx, database["workspace_id"])
    g = acquire(tx, pid)
    with tx() as c:
        core.renew(c, g.runtime_id, g.fencing_token, "boot-A", 1)
    fake.inspect_answer = ContainerState.UNKNOWN
    assert agent.stop(g.runtime_id).withheld == "docker_unknown"
    assert runtime_row(tx, g.runtime_id)["stop_confirmed_at"] is None


def test_previous_agent_group_is_never_killed_across_boots_or_reused_pids(tmp_path, monkeypatch):
    from profilehub.agent import journal as J
    j = Journal(tmp_path / "j")
    j.close()
    me = json.loads((tmp_path / "j" / "agent.json").read_text())
    killed: list[int] = []
    monkeypatch.setattr(J.os, "killpg", lambda pg, sig: killed.append(pg) if sig else None)
    for record in ({**me, "pid": 999999, "pgid": 999999, "boot": "another-boot"},  # rebooted since
                   {**me, "pid": 999999, "pgid": 999999, "started": None},  # unverifiable record
                   {**me, "pid": os.getppid(), "pgid": os.getppid(), "started": "not-its-start-time"}):  # reused pid
        (tmp_path / "j" / "agent.json").write_text(json.dumps(record))
        j2 = Journal(tmp_path / "j")
        assert j2.kill_previous_agent_group() is False
        j2.close()
    assert [k for k in killed if k] == []
