"""S1.6 fencing with real runtime containers (DEV, TEST-SITE), round 2.

A runtime opens a heartbeat page on the test site that pings
`/ping?rt=<runtime_id>` every 250 ms through the proxy. The site records
every ping, so the report shows, from the website's side, when a runtime
stopped acting and that two runtimes of one profile never overlapped.

Coordinator: profilehub.coordinator.core on its own Postgres database, with a
1 s expiry tick. Agent: profilehub.agent.fencing (create/start gates, durable
journal, tri-state Docker, absolute grants). TTL is shortened to 12 s (margin
4 s, renew every 3 s) so faults play out in seconds; production is 30/8/10.

What changed after REVIEW_V4_FOLLOWUP:
- A stopped runtime that ran is `recovery_required` until its session is
  resolved: S1.6 saves no session, so that is the expected outcome (the save
  path is S1.7). Only a runtime that never ran comes back Ready.
- New real cases: stop while the container is being created / while the
  browser is starting, agent SIGKILL then reconcile by a new agent process,
  agent SIGSTOP (a real stopped process), Docker not answering.
- The in-process freeze is labelled as the fault shim it is.

    PH_S16_ENGINE=camoufox PYTHONPATH=backend backend/.venv/bin/python spikes/s1_6_fencing/fencing.py
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import platform
import queue
import shutil
import signal
import subprocess
import sys
import threading
import time
import urllib.request
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(HERE))
import backend as B  # noqa: E402

S = B.S
from profilehub import db as phdb  # noqa: E402
from profilehub.agent import fencing as F  # noqa: E402
from profilehub.agent.journal import Journal  # noqa: E402
from profilehub.cli import ensure_workspace, sync_engine_builds  # noqa: E402
from profilehub.coordinator import core  # noqa: E402

ENGINE = os.environ.get("PH_S16_ENGINE", "camoufox")
OUT = Path(os.environ["PH_S16_OUT"]) if os.environ.get("PH_S16_OUT") else HERE / ("out" if ENGINE == "camoufox" else f"out-{ENGINE}")
TTL, MARGIN, EVERY = 12, 4.0, 3.0
IMAGE, PLATFORM = S.IMAGES[ENGINE]
BUILD = {"camoufox": "camoufox@156.0.1-beta.36+a1",
         "fingerprint_chromium": "fingerprint_chromium@148.0.7778.215+a1"}[ENGINE]
WORKER = "w-s16"
PING_SLACK_S = 1.0  # a ping in flight when the kill lands may still be recorded


def dev_env(name: str) -> str:
    for line in (ROOT / ".dev" / "profilehub.env").read_text().splitlines():
        if line.startswith(name + "="):
            return line.split("=", 1)[1]
    raise SystemExit(f"{name} missing in .dev/profilehub.env")


def fresh_database() -> str:
    base = dev_env("PROFILEHUB_DATABASE_URL")
    url = base.rsplit("/", 1)[0] + "/profilehub_s16"
    with psycopg.connect(base, autocommit=True) as c:
        c.execute("DROP DATABASE IF EXISTS profilehub_s16 WITH (FORCE)")
        c.execute("CREATE DATABASE profilehub_s16")
    phdb.migrate(url)
    return url


class World:
    def __init__(self, url: str) -> None:
        self.url = url
        self.offset = 0.0  # site clock - host clock
        self.stop_tick = threading.Event()
        self.tick_errors: list[str] = []

    @contextlib.contextmanager
    def tx(self):
        with psycopg.connect(self.url, row_factory=dict_row) as conn, conn.transaction():
            yield conn

    def tick(self) -> None:
        while not self.stop_tick.is_set():
            try:
                with self.tx() as c:
                    core.expire_leases(c)
            except Exception as e:  # noqa: BLE001
                self.tick_errors.append(type(e).__name__)
            time.sleep(1.0)

    def site_now(self) -> float:
        with urllib.request.urlopen("http://127.0.0.1:18100/_now", timeout=5) as r:
            return json.loads(r.read())["now"]

    def pings(self) -> list[dict]:
        with urllib.request.urlopen("http://127.0.0.1:18100/_pings", timeout=10) as r:
            return [{**p, "at": p["at"] - self.offset} for p in json.loads(r.read())]

    def state(self, pid: uuid.UUID) -> str:
        with self.tx() as c:
            return c.execute("SELECT lifecycle_state FROM browser_profile WHERE id = %s", (pid,)).fetchone()["lifecycle_state"]

    def runtime(self, rid) -> dict:
        with self.tx() as c:
            return c.execute("SELECT state, data_state, stop_confirmed_at, stop_evidence FROM runtime WHERE id = %s",
                             (rid,)).fetchone()


def docker_boot_id() -> str:
    out = subprocess.run(["docker", "run", "--rm", "--network", "none", "--entrypoint", "cat", IMAGE,
                          "/proc/sys/kernel/random/boot_id"], capture_output=True, text=True, check=True)
    return out.stdout.strip()


def make_profile(world: World, ws: uuid.UUID) -> uuid.UUID:
    with world.tx() as c:
        pid = c.execute(
            """INSERT INTO browser_profile (workspace_id, name, engine, engine_build_id, target_os, identity_request,
                   lifecycle_state, pending_operation) VALUES (%s, %s, %s, %s, 'windows', %s, 'maintenance', 'initial')
               RETURNING id""",
            (ws, f"s16-{uuid.uuid4().hex[:6]}", ENGINE, BUILD, Jsonb({}))).fetchone()["id"]
    with world.tx() as c:
        op, _ = core.begin_maintenance(c, pid, "initial")
        # r0 is typed: an empty initial state, not a browser snapshot (S1.6 saves no session data).
        core.register_snapshot(c, op, uuid.uuid4(), fmt="initial-empty/v1", engine=ENGINE, engine_build_id=BUILD,
                               object_key=None, ciphertext_sha256=hashlib.sha256(b"").hexdigest(), size=0,
                               envelope={"note": "S1.6 has no session data"}, status="uploaded")
    with world.tx() as c:
        core.commit(c, op)
    return pid


# --- analysis ------------------------------------------------------------------


def ping_window(pings: list[dict], rt) -> dict[str, Any]:
    mine = [p["at"] for p in pings if p["rt"] == str(rt)]
    return {"count": len(mine), "first": min(mine) if mine else None, "last": max(mine) if mine else None}


def pings_after(world: World, rt, t: float) -> list[float]:
    return [p["at"] for p in world.pings() if p["rt"] == str(rt) and p["at"] > t]


def event_time(h: F.RuntimeHandle, name: str) -> float | None:
    for e in h.events:
        if e["event"] == name:
            return e["t"]
    return None


def container_logs(name: str) -> list[str]:
    out = S.sh(["docker", "logs", name], check=False)
    return (out.stdout + out.stderr).splitlines()


def try_second_acquire(world: World, pid) -> str:
    try:
        with world.tx() as c:
            core.acquire_runtime(c, pid, WORKER)
        return "GRANTED"
    except core.CoordinatorError as e:
        return e.code


def runner_deadline_wall(backend: B.SpikeBackend, h) -> float | None:
    """When the runner's own deadman will fire, read from the runner itself."""
    r = backend.health(h)
    rem = (r.get("body") or {}).get("grant_remaining_s") if r.get("status") == 200 else None
    return time.time() + rem if rem is not None else None


# --- scenario scaffolding ---------------------------------------------------------


@dataclass
class Ctx:
    world: World
    pid: uuid.UUID
    ws: uuid.UUID
    identity: dict
    boot: str
    name: str
    backend: B.SpikeBackend
    journal_dir: Path
    agents: list

    def agent(self) -> F.Agent:
        """A fresh agent process on this worker (new instance: it reconciles first)."""
        a = F.Agent(self.world.tx, WORKER, self.boot, backend=self.backend, journal=Journal(self.journal_dir),
                    clock=B.clock_map(), margin_s=MARGIN, renew_every_s=EVERY, settle_timeout_s=240)
        a.register("dev-arm64", "arm64")
        a.reconcile_report = a.reconcile()
        self.agents.append(a)
        return a


def scenario(world, ws, identity, boot, name: str, body, pre_delay_s: float = 0.0) -> dict[str, Any]:
    print(f"== {name}", flush=True)
    pid = make_profile(world, ws)
    jdir = OUT / "journals" / name
    shutil.rmtree(jdir, ignore_errors=True)
    backend = B.SpikeBackend(ENGINE, identity, WORKER, tag=name, profile_id=str(pid), proxy=S.proxy_spec("http"),
                             pre_delay_s=pre_delay_s)
    ctx = Ctx(world, pid, ws, identity, boot, name, backend, jdir, [])
    try:
        result = body(ctx)
    except Exception as e:  # noqa: BLE001 - keep the evidence of the other scenarios
        import traceback
        result = {"error": f"{type(e).__name__}: {str(e)[:300]}", "trace": traceback.format_exc()[-1500:]}
    finally:
        for a in ctx.agents:
            with contextlib.suppress(Exception):
                a.shutdown()
        backend.finish()
    result["final_state"] = world.state(pid)
    result["agent_events"] = [e for a in ctx.agents for h in a.runtimes.values() for e in h.events]
    result["backend_events"] = [{k: v for k, v in e.items() if k != "body"} for e in backend.log]
    return result


def acquire_and_start(ctx: Ctx, agent: F.Agent):
    with ctx.world.tx() as c:
        g = core.acquire_runtime(c, ctx.pid, WORKER)
    h = agent.start(g)
    with ctx.world.tx() as c:
        core.activate(c, g.runtime_id, g.fencing_token)
    return g, h


def absent(name: str) -> bool:
    return F.ContainerState.ABSENT == B.DockerOps().inspect(name)


# --- scenarios -------------------------------------------------------------------


def s_normal(ctx: Ctx):
    agent = ctx.agent()
    g, h = acquire_and_start(ctx, agent)
    sandbox = ctx.backend.sandbox(h)  # what the kernel says about the browser processes (V4-05 evidence)
    time.sleep(15)
    renewed = sum(1 for e in h.events if e["event"] == "renewed")
    pushed = sum(1 for e in ctx.backend.log if e["event"] == "grant_pushed")
    stopped_at = time.time()
    r = agent.stop(g.runtime_id, close=ctx.backend.close)
    time.sleep(2)
    w = ping_window(ctx.world.pings(), g.runtime_id)
    late = pings_after(ctx.world, g.runtime_id, stopped_at + PING_SLACK_S)
    gate = next((e for e in ctx.backend.log if e["event"] == "runner_started"), {})
    ready = next((e for e in ctx.backend.log if e["event"] == "runner_ready"), {})
    return {"renewals": renewed, "grants_pushed": pushed, "state_after_stop": r.state, "withheld": r.withheld,
            "pings": w["count"], "pings_after_stop": len(late), "container_absent": absent(h.name),
            "networks_at_started": gate.get("networks_at_started"), "preflight": ready.get("preflight"),
            "sandbox": {"summary": sandbox.get("summary"), "runner": sandbox.get("runner"),
                        "processes": B.sandbox_detail(sandbox),
                        "chrome_sandbox_page": (sandbox.get("chrome_sandbox_page") or "")[:2000] or None},
            "pass": renewed >= 3 and pushed >= 3 and r.state == "recovery_required" and w["count"] > 0
                    and not late and absent(h.name)}


def s_partition(ctx: Ctx):
    agent = ctx.agent()
    g, h = acquire_and_start(ctx, agent)
    time.sleep(5)
    agent.net.drop_requests = True
    t_cut = time.time()
    time.sleep(TTL + 6)
    fenced = event_time(h, "fenced")
    second = try_second_acquire(ctx.world, ctx.pid)
    state_during = ctx.world.state(ctx.pid)
    w = ping_window(ctx.world.pings(), g.runtime_id)
    agent.net.drop_requests = False
    r = agent.stop(g.runtime_id)
    return {"cut_at": t_cut, "fenced_after_cut_s": round(fenced - t_cut, 2) if fenced else None,
            "last_ping_after_fence_s": round(w["last"] - fenced, 2) if fenced and w["last"] else None,
            "second_acquire_during_outage": second, "state_during_outage": state_during, "state_after_proof": r.state,
            "pass": bool(fenced) and w["last"] is not None and w["last"] <= fenced + PING_SLACK_S
                    and second != "GRANTED" and state_during == "recovery_required" and r.state == "recovery_required"}


def s_agent_frozen_shim(ctx: Ctx):
    """In-process freeze switch (no renew, no kill); the runner's deadman alone acts."""
    agent = ctx.agent()
    g, h = acquire_and_start(ctx, agent)
    time.sleep(5)
    agent.net.frozen = True
    runner_deadline = runner_deadline_wall(ctx.backend, h)
    time.sleep(TTL + 6)
    deadman = any(line.startswith("PH:DEADMAN") for line in ctx.backend.runtimes[h.name].lines)
    w = ping_window(ctx.world.pings(), g.runtime_id)
    second = try_second_acquire(ctx.world, ctx.pid)
    agent.net.frozen = False
    time.sleep(1)
    r = agent.stop(g.runtime_id)
    return {"runner_deadman_fired": deadman,
            "last_ping_after_runner_deadline_s": round(w["last"] - runner_deadline, 2) if w["last"] and runner_deadline else None,
            "second_acquire_during_freeze": second, "state_after_proof": r.state,
            "pass": deadman and runner_deadline is not None and w["last"] is not None
                    and w["last"] <= runner_deadline + PING_SLACK_S and second != "GRANTED"
                    and r.state == "recovery_required"}


def s_ack_lost(ctx: Ctx, delay: float = 0.0):
    agent = ctx.agent()
    g, h = acquire_and_start(ctx, agent)
    time.sleep(5)
    if delay:
        agent.net.ack_delay_s = delay
    else:
        agent.net.drop_acks = True
    t_fault = time.time()
    time.sleep(TTL + 4)
    fenced = event_time(h, "fenced")
    w = ping_window(ctx.world.pings(), g.runtime_id)
    agent.net.drop_acks = False
    agent.net.ack_delay_s = 0
    with ctx.world.tx() as c:
        lease = c.execute("SELECT state, renew_sequence FROM profile_lease WHERE profile_id = %s", (ctx.pid,)).fetchone()
    r = agent.stop(g.runtime_id)
    late = [e for e in h.events if e["event"] == "late_ack_ignored"]
    return {"fault_at": t_fault, "fenced_after_fault_s": round(fenced - t_fault, 2) if fenced else None,
            "last_ping_after_fence_s": round(w["last"] - fenced, 2) if fenced and w["last"] else None,
            "coordinator_lease_meanwhile": dict(lease) if lease else None, "late_acks_ignored": len(late),
            "state_after_proof": r.state,
            "pass": bool(fenced) and w["last"] is not None and w["last"] <= fenced + PING_SLACK_S
                    and r.state == "recovery_required"}


def s_container_pause(ctx: Ctx):
    agent = ctx.agent()
    g, h = acquire_and_start(ctx, agent)
    time.sleep(4)
    runner_deadline = runner_deadline_wall(ctx.backend, h)
    S.sh(["docker", "pause", h.name])
    paused_at = time.time()
    time.sleep(TTL + 4)
    S.sh(["docker", "unpause", h.name], check=False)
    unpaused_at = time.time()
    time.sleep(6)
    after = pings_after(ctx.world, g.runtime_id, unpaused_at - 0.5)
    deadman = any(line.startswith("PH:DEADMAN") for line in ctx.backend.runtimes[h.name].lines)
    r = agent.stop(g.runtime_id)
    return {"paused_s": round(unpaused_at - paused_at, 1), "runner_deadman_fired": deadman,
            "agent_fenced_while_paused": h.fenced_reason, "pings_after_unpause": len(after),
            "last_ping_after_unpause_s": round(max(after) - unpaused_at, 2) if after else None,
            "runner_deadline_before_pause_s": round(runner_deadline - paused_at, 2) if runner_deadline else None,
            "state_after_proof": r.state,
            "pass": h.fenced_reason is not None and (not after or max(after) - unpaused_at <= 1.5)
                    and r.state == "recovery_required"}


def s_host_suspend(ctx: Ctx):
    """Freeze switch on the agent plus `docker pause` (not a real VM suspend)."""
    agent = ctx.agent()
    g, h = acquire_and_start(ctx, agent)
    time.sleep(4)
    agent.net.frozen = True
    S.sh(["docker", "pause", h.name])
    time.sleep(TTL + 4)
    second = try_second_acquire(ctx.world, ctx.pid)
    state_during = ctx.world.state(ctx.pid)
    S.sh(["docker", "unpause", h.name], check=False)
    agent.net.frozen = False
    resumed = time.time()
    time.sleep(5)
    after = pings_after(ctx.world, g.runtime_id, resumed - 0.5)
    r = agent.stop(g.runtime_id)
    return {"second_acquire_while_suspended": second, "state_while_suspended": state_during,
            "pings_after_resume": len(after),
            "last_ping_after_resume_s": round(max(after) - resumed, 2) if after else None,
            "state_after_proof": r.state,
            "pass": second != "GRANTED" and state_during == "recovery_required"
                    and (not after or max(after) - resumed <= 1.5) and r.state == "recovery_required"}


def s_slow_start(ctx: Ctx):
    """Start takes longer than one TTL; renewals during the start keep the grant."""
    agent = ctx.agent()
    g, h = acquire_and_start(ctx, agent)
    ready_at = next((e["t"] for e in ctx.backend.log if e["event"] == "runner_ready"), 0)
    renew_during_start = sum(1 for e in h.events if e["event"] in ("renewed", "renew_lost") and e["t"] <= ready_at)
    time.sleep(6)
    w = ping_window(ctx.world.pings(), g.runtime_id)
    r = agent.stop(g.runtime_id, close=ctx.backend.close)
    return {"start_delay_s": ctx.backend.pre_delay_s, "renewals_during_start": renew_during_start,
            "fenced": h.fenced_reason, "pings": w["count"], "state_after_stop": r.state,
            "pass": renew_during_start >= 3 and h.fenced_reason is None and w["count"] > 0
                    and r.state == "recovery_required"}


def s_slow_start_partition(ctx: Ctx):
    """Slow start AND the coordinator becomes unreachable: never a browser past the grant."""
    agent = ctx.agent()
    with ctx.world.tx() as c:
        g = core.acquire_runtime(c, ctx.pid, WORKER)
    threading.Timer(2.0, lambda: setattr(agent.net, "drop_requests", True)).start()
    h = agent.start(g)
    time.sleep(3)
    w = ping_window(ctx.world.pings(), g.runtime_id)
    started = any(e["event"] == "start_called" for e in ctx.backend.log)
    agent.net.drop_requests = False
    r = agent.stop(g.runtime_id)
    return {"fenced": h.fenced_reason, "container_started": started, "pings": w["count"],
            "evidence": {k: r.evidence.get(k) for k in ("never_created", "never_started")} if r.evidence else None,
            "state_after_proof": r.state,
            "pass": h.fenced_reason is not None and not started and w["count"] == 0 and r.state == "ready"}


def s_duplicate_start(ctx: Ctx):
    agent = ctx.agent()
    g, h = acquire_and_start(ctx, agent)
    h2 = agent.start(g)
    containers = S.sh(["docker", "ps", "-q", "--filter", "label=ph.spike=s16"]).stdout.split()
    r = agent.stop(g.runtime_id, close=ctx.backend.close)
    return {"same_handle": h is h2, "containers": len(containers), "state_after_stop": r.state,
            "pass": h is h2 and len(containers) == 1 and r.state == "recovery_required"}


def s_late_start(ctx: Ctx):
    agent = ctx.agent()
    with ctx.world.tx() as c:
        g = core.acquire_runtime(c, ctx.pid, WORKER)
    r = agent.stop(g.runtime_id)  # the stop wins: revoke + proof before any container
    h = agent.start(g)  # the queued start arrives late
    containers = S.sh(["docker", "ps", "-aq", "--filter", "label=ph.spike=s16"]).stdout.split()
    refused = [e for e in h.events if e["event"] in ("start_refused", "create_refused")]
    return {"state_after_proof": r.state, "start_refused": [e.get("reason") for e in refused],
            "containers_created": len(containers), "fresh_acquire_after_proof": try_second_acquire(ctx.world, ctx.pid),
            "pass": bool(refused) and not h.container and len(containers) == 0 and r.state == "ready"}


def s_stop_during_create(ctx: Ctx):
    """The stop arrives while the container is being created (slow pull)."""
    agent = ctx.agent()
    with ctx.world.tx() as c:
        g = core.acquire_runtime(c, ctx.pid, WORKER)
    t = threading.Thread(target=agent.start, args=(g,), daemon=True)
    t.start()
    assert ctx.backend.create_called.wait(60)
    time.sleep(1.0)
    stop_called = time.time()
    r = agent.stop(g.runtime_id)
    proof_at = time.time()
    t.join(120)
    log = [e["event"] for e in ctx.backend.log]
    created_at = next((e["t"] for e in ctx.backend.log if e["event"] == "container_created"), None)
    w = ping_window(ctx.world.pings(), g.runtime_id)
    return {"stop_waited_for_create_s": round(proof_at - stop_called, 2),
            "proof_after_create_settled": created_at is not None and proof_at >= created_at,
            "container_started": "start_called" in log, "pings": w["count"], "container_absent": absent(agent.container_name(g.runtime_id)),
            "evidence": {k: r.evidence.get(k) for k in ("never_created", "never_started", "remove_outcome")} if r.evidence else None,
            "state_after_proof": r.state,
            "pass": r.withheld is None and created_at is not None and proof_at >= created_at
                    and "start_called" not in log and w["count"] == 0 and r.state == "ready"
                    and absent(agent.container_name(g.runtime_id))}


def s_stop_during_start(ctx: Ctx):
    """The stop arrives after the container exists, while the browser is starting."""
    agent = ctx.agent()
    with ctx.world.tx() as c:
        g = core.acquire_runtime(c, ctx.pid, WORKER)
    t = threading.Thread(target=agent.start, args=(g,), daemon=True)
    t.start()
    assert ctx.backend.start_called.wait(120)
    time.sleep(0.8)
    r = agent.stop(g.runtime_id)
    proof_at = time.time()
    t.join(120)
    time.sleep(3)
    late = pings_after(ctx.world, g.runtime_id, proof_at)
    w = ping_window(ctx.world.pings(), g.runtime_id)
    name = agent.container_name(g.runtime_id)
    rt = ctx.backend.runtimes.get(name)
    return {"ready_before_stop": any(e["event"] == "runner_ready" for e in ctx.backend.log if e["t"] <= proof_at),
            "pings": w["count"], "pings_after_proof": len(late), "container_absent": absent(name),
            "start_cli_exited": rt is not None and rt.proc is not None and rt.proc.poll() is not None,
            "evidence": {k: r.evidence.get(k) for k in ("never_created", "never_started", "remove_outcome")} if r.evidence else None,
            "agent_events": [e["event"] for h in agent.runtimes.values() for e in h.events][-4:],
            "state_after_proof": r.state,
            "pass": r.withheld is None and not late and absent(name) and r.state == "recovery_required"}


def _spawn_agent(ctx: Ctx) -> tuple[subprocess.Popen, queue.Queue, list[dict]]:
    cfg = {"db_url": ctx.world.url, "profile_id": str(ctx.pid), "proxy_pass": S.PROXY_PASS,
           "journal": str(ctx.journal_dir), "worker": WORKER, "boot": ctx.boot, "engine": ENGINE,
           "identity": ctx.identity, "ttl": TTL, "margin": MARGIN, "every": EVERY, "tag": ctx.name}
    env = {**os.environ, "PYTHONPATH": str(ROOT / "backend")}
    proc = subprocess.Popen([sys.executable, str(HERE / "agent_proc.py")], stdin=subprocess.PIPE,
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, bufsize=1, env=env,
                            start_new_session=True)
    proc.stdin.write(json.dumps(cfg) + "\n")
    proc.stdin.close()
    q: queue.Queue = queue.Queue()
    lines: list[dict] = []

    def pump():
        for line in proc.stdout:
            try:
                obj = json.loads(line)
            except ValueError:
                obj = {"raw": S.redact(line.rstrip())[:300]}
            obj["seen_at"] = time.time()
            lines.append(obj)
            q.put(obj)

    threading.Thread(target=pump, daemon=True).start()
    return proc, q, lines


def _wait_started(q: queue.Queue, proc: subprocess.Popen, timeout: float = 300) -> dict:
    end = time.time() + timeout
    while time.time() < end:
        try:
            obj = q.get(timeout=1)
        except queue.Empty:
            if proc.poll() is not None:
                raise RuntimeError("agent process exited before the runtime started")
            continue
        if obj.get("event") == "started":
            return obj
    raise RuntimeError("agent process did not start the runtime")


def _wait_heartbeat(world: World, rt: str, timeout: float = 120) -> None:
    end = time.time() + timeout
    while time.time() < end:
        if ping_window(world.pings(), rt)["count"] >= 4:
            return
        time.sleep(0.5)
    raise RuntimeError("no heartbeat from the runtime")


def _last_worker_deadline(lines: list[dict]) -> float | None:
    """The latest deadline the runner can hold: the max over every grant ever
    SENT (spec + pushes started), since a push in flight when the agent is
    stopped or killed may still land."""
    sent = [e["deadline"] for e in list(lines) if e.get("src") == "push"]
    return max(sent) if sent else None


def s_agent_sigkill_then_reconcile(ctx: Ctx):
    """A real agent process is SIGKILLed with its container alive; a new agent
    process on the same boot must reconcile before anything else."""
    proc, q, lines = _spawn_agent(ctx)
    info = _wait_started(q, proc)
    rt, name = info["runtime_id"], info["container"]
    _wait_heartbeat(ctx.world, rt)
    time.sleep(3)
    clock = B.clock_map()
    os.killpg(proc.pid, signal.SIGKILL)
    killed_at = time.time()
    proc.wait(10)
    time.sleep(0.5)  # let the pump drain what the process printed before it died
    worker_deadline = _last_worker_deadline(lines)
    runner_deadline = time.time() + (worker_deadline - clock.worker_now()) if worker_deadline else None
    time.sleep(TTL + 2)
    logs = container_logs(name)
    deadman = any(line.startswith("PH:DEADMAN") for line in logs)
    second = try_second_acquire(ctx.world, ctx.pid)
    w_old = ping_window(ctx.world.pings(), rt)
    agent = ctx.agent()  # new process instance: register + reconcile (removes the container, proves the runtime)
    report = agent.reconcile_report
    state_after = ctx.world.state(ctx.pid)
    with ctx.world.tx() as c:
        accepted = core.accept_head(c, ctx.pid, uuid.uuid4(), "S1.6: agent crash, no session saved")
    g2, h2 = acquire_and_start(ctx, agent)  # the profile can run again, on the new agent
    time.sleep(4)
    w_new = ping_window(ctx.world.pings(), g2.runtime_id)
    agent.stop(g2.runtime_id, close=ctx.backend.close)
    return {"killed_at": killed_at, "runner_deadman_fired": deadman,
            "last_ping_after_runner_deadline_s": round(w_old["last"] - runner_deadline, 2) if w_old["last"] and runner_deadline else None,
            "second_acquire_before_reconcile": second, "reconcile": report, "state_after_reconcile": state_after,
            "state_after_admin_accept": accepted, "new_runtime_pings": w_new["count"],
            "gap_between_runtimes_s": round(w_new["first"] - w_old["last"], 2) if w_new["first"] and w_old["last"] else None,
            "pass": deadman and runner_deadline is not None and w_old["last"] <= runner_deadline + PING_SLACK_S
                    and second != "GRANTED" and name in report["removed"]
                    and report["proofs"].get(rt) == "recovery_required" and not report["withheld"]
                    and accepted == "ready" and w_new["count"] > 0 and w_new["first"] > w_old["last"]}


def s_agent_sigstop_real(ctx: Ctx):
    """A real agent process is SIGSTOPped: only the runner's deadman can act.
    After SIGCONT the old agent fences its runtime itself; it is then killed and
    a new agent reconciles."""
    proc, q, lines = _spawn_agent(ctx)
    info = _wait_started(q, proc)
    rt, name = info["runtime_id"], info["container"]
    _wait_heartbeat(ctx.world, rt)
    time.sleep(3)
    clock = B.clock_map()
    os.kill(proc.pid, signal.SIGSTOP)
    stopped_at = time.time()
    time.sleep(0.5)  # let the pump drain what the process printed before it stopped
    worker_deadline = _last_worker_deadline(lines)
    runner_deadline = time.time() + (worker_deadline - clock.worker_now()) if worker_deadline else None
    time.sleep(TTL + 4)
    logs = container_logs(name)
    deadman = any(line.startswith("PH:DEADMAN") for line in logs)
    second = try_second_acquire(ctx.world, ctx.pid)
    state_during = ctx.world.state(ctx.pid)
    w = ping_window(ctx.world.pings(), rt)
    os.kill(proc.pid, signal.SIGCONT)
    time.sleep(3)
    fenced_after_cont = [e for e in lines if e.get("src") == "agent" and e.get("event") == "fenced"]
    os.killpg(proc.pid, signal.SIGKILL)
    proc.wait(10)
    agent = ctx.agent()
    report = agent.reconcile_report
    return {"stopped_at": stopped_at, "runner_deadman_fired": deadman,
            "last_ping_after_runner_deadline_s": round(w["last"] - runner_deadline, 2) if w["last"] and runner_deadline else None,
            "second_acquire_while_stopped": second, "state_while_stopped": state_during,
            "old_agent_fenced_after_sigcont": fenced_after_cont[0].get("reason") if fenced_after_cont else None,
            "reconcile": report,
            "pass": deadman and runner_deadline is not None and w["last"] is not None
                    and w["last"] <= runner_deadline + PING_SLACK_S and second != "GRANTED"
                    and state_during == "recovery_required" and bool(fenced_after_cont)
                    and report["proofs"].get(rt) == "recovery_required" and not report["withheld"]}


def _egress_probes() -> int:
    return sum(1 for r in S.site_log() if r["path"] == "/_egress")


def _probe_hits() -> dict[str, int]:
    """Requests the site received per probe path (/_egress and the redirect fixtures)."""
    out: dict[str, int] = {}
    for r in S.site_log():
        if r["path"].startswith("/_egress"):
            out[r["path"]] = out.get(r["path"], 0) + 1
    return out


def _refused_before_ready(ctx: Ctx, code: str, reasons: tuple[str, ...] | None) -> dict[str, Any]:
    """REVIEW_V6 §5: a managed launch whose proxy preflight is missing or fails
    never reaches READY, and the stop afterwards leaves the session unresolved."""
    probes_before, rejected_before, hits_before = _egress_probes(), S.proxy_log()["http_rejected"], _probe_hits()
    agent = ctx.agent()
    with ctx.world.tx() as c:
        g = core.acquire_runtime(c, ctx.pid, WORKER)
    h = agent.start(g)  # nothing activates it: the runtime never reports READY
    probes = _egress_probes() - probes_before
    rejected = S.proxy_log()["http_rejected"] - rejected_before  # 407 answers from the test proxy
    hits = {k: v - hits_before.get(k, 0) for k, v in _probe_hits().items() if v - hits_before.get(k, 0)}
    failed = next((e for e in ctx.backend.log if e["event"] == "start_failed"), {})
    payload = failed.get("payload") or {}
    try:
        detail = json.loads(payload.get("message") or "{}")
    except ValueError:
        detail = {}
    started = any(e["event"] == "runner_started" for e in ctx.backend.log)
    ready = any(e["event"] == "runner_ready" for e in ctx.backend.log)
    r = agent.stop(g.runtime_id, close=ctx.backend.close)
    beats = [p for p in ctx.world.pings() if p["rt"] == str(g.runtime_id)]
    out = {"launch_failed": payload.get("code"), "preflight": detail or None, "browser_started": started,
           "ready": ready, "agent_saw": [e["event"] for e in h.events if e["event"] in ("started", "start_failed", "fenced")],
           "egress_probes_at_site": probes, "probe_hits": hits, "proxy_auth_rejections": rejected,
           "heartbeats": len(beats),
           "state_after_stop": r.state,
           "container_absent": absent(h.name)}
    out["pass"] = (payload.get("code") == code and not ready and not beats and r.state == "recovery_required"
                   and out["container_absent"] and "start_failed" in out["agent_saw"]
                   and (reasons is None or detail.get("reason") in reasons))
    return out


def s_preflight_missing(ctx: Ctx):
    ctx.backend.spec_overrides["preflight"] = None
    out = _refused_before_ready(ctx, "preflight_required", None)
    out["pass"] = out["pass"] and not out["browser_started"] and out["egress_probes_at_site"] == 0
    return out


def s_preflight_wrong_egress(ctx: Ctx):
    real = B.proxy_exit_ips()
    ctx.backend.spec_overrides["preflight"] = {"url": f"http://{S.SITE}:8000/_egress", "scope": "dev_fixture",
                                               "expect": {"egress_ip_in": ["192.0.2.10"]}}  # TEST-NET: never the proxy
    out = _refused_before_ready(ctx, "proxy_preflight_failed", ("egress_unexpected",))
    out["proxy_exit_actual"] = real
    out["pass"] = (out["pass"] and out["browser_started"] and out["egress_probes_at_site"] == 1
                   and (out["preflight"] or {}).get("egress_ip") in real)
    return out


def s_preflight_proxy_auth_fails(ctx: Ctx):
    ctx.backend.proxy = S.proxy_spec("http", password="wrong-" + uuid.uuid4().hex[:8])
    out = _refused_before_ready(ctx, "proxy_preflight_failed", ("probe_status", "probe_error"))
    out["pass"] = (out["pass"] and out["browser_started"] and out["egress_probes_at_site"] == 0
                   and out["proxy_auth_rejections"] > 0)
    return out


def _preflight_redirect(ctx: Ctx, path: str):
    """REVIEW_V7 V7-01: the probe redirects to an endpoint that WOULD answer with the
    expected egress. It must fail on the redirect itself, and no later hop may be
    requested (the browser never follows)."""
    ctx.backend.spec_overrides["preflight"] = {"url": f"http://{S.SITE}:8000{path}", "scope": "dev_fixture",
                                               "expect": {"egress_ip_in": B.proxy_exit_ips()}}
    out = _refused_before_ready(ctx, "proxy_preflight_failed", ("probe_redirect",))
    hits = out["probe_hits"]
    out["pass"] = (out["pass"] and out["browser_started"] and hits.get(path) == 1
                   and sum(v for k, v in hits.items() if k != path) == 0)
    return out


def s_docker_unavailable(ctx: Ctx):
    """While Docker does not answer, no stop proof is sent and no new runtime is granted."""
    agent = ctx.agent()
    g, h = acquire_and_start(ctx, agent)
    time.sleep(3)
    ctx.backend.env = {"DOCKER_HOST": "unix:///nonexistent/docker.sock"}
    r1 = agent.stop(g.runtime_id)
    unconfirmed = ctx.world.runtime(g.runtime_id)["stop_confirmed_at"] is None
    second = try_second_acquire(ctx.world, ctx.pid)
    ctx.backend.env = None
    r2 = agent.stop(g.runtime_id)
    return {"first_stop_withheld": r1.withheld, "runtime_unconfirmed_meanwhile": unconfirmed,
            "second_acquire_meanwhile": second, "second_stop_state": r2.state,
            "pass": r1.withheld == "docker_unknown" and unconfirmed and second != "GRANTED"
                    and r2.state == "recovery_required" and absent(h.name)}


def main() -> int:
    os.umask(0o077)
    OUT.mkdir(parents=True, exist_ok=True)
    S.OUT = OUT  # logs of this spike go to its own out/
    core.RUNTIME_TTL_S = TTL
    started = time.time()
    url = fresh_database()
    world = World(url)
    with world.tx() as c:
        ws = ensure_workspace(c)["id"]
        sync_engine_builds(c, paused={})  # engine harness: both engines
    boot = docker_boot_id()
    for leftover in S.sh(["docker", "ps", "-aq", "--filter", "label=ph.spike=s16"]).stdout.split():
        S.sh(["docker", "rm", "-f", leftover], check=False)
    ips = S.setup_network()
    world.offset = world.site_now() - time.time()
    identity = S.gen_identity(ENGINE, "windows")
    clock = B.clock_map()
    threading.Thread(target=world.tick, daemon=True).start()
    results: dict[str, Any] = {}
    only = set(filter(None, os.environ.get("PH_S16_ONLY", "").split(",")))
    for entry in (
        ("normal_renew_and_stop", s_normal),
        ("partition_requests_lost", s_partition),
        ("agent_frozen_shim", s_agent_frozen_shim),
        ("agent_sigstop_real", s_agent_sigstop_real),
        ("agent_sigkill_then_reconcile", s_agent_sigkill_then_reconcile),
        ("ack_lost", s_ack_lost),
        ("ack_delayed_past_deadline", lambda ctx: s_ack_lost(ctx, delay=TTL)),
        ("container_paused_past_ttl", s_container_pause),
        ("host_suspend_shim_and_pause", s_host_suspend),
        ("slow_start_longer_than_ttl", s_slow_start, TTL + 2),
        ("slow_start_with_partition", s_slow_start_partition, TTL + 2),
        ("stop_during_create", s_stop_during_create, 6.0),
        ("stop_during_browser_start", s_stop_during_start),
        ("duplicate_start", s_duplicate_start),
        ("start_after_stop_proof", s_late_start),
        ("docker_unavailable_no_proof", s_docker_unavailable),
        ("preflight_missing_refused", s_preflight_missing),
        ("preflight_wrong_egress_never_ready", s_preflight_wrong_egress),
        ("preflight_proxy_auth_fails_never_ready", s_preflight_proxy_auth_fails),
        ("preflight_redirect_same_host_refused", lambda ctx: _preflight_redirect(ctx, "/_egress_redirect_same")),
        ("preflight_redirect_other_origin_refused", lambda ctx: _preflight_redirect(ctx, "/_egress_redirect_other")),
        ("preflight_redirect_chain_refused", lambda ctx: _preflight_redirect(ctx, "/_egress_redirect_chain")),
    ):
        name, body, *opt = entry
        if only and name not in only:
            continue
        results[name] = scenario(world, ws, identity, boot, name, body, *opt)
        print(json.dumps({name: results[name].get("pass", results[name].get("error"))}), flush=True)
    world.stop_tick.set()
    image_id = S.sh(["docker", "image", "inspect", "-f", "{{.Id}}", IMAGE]).stdout.strip()
    image_src = S.sh(["docker", "image", "inspect", "-f", '{{index .Config.Labels "ph.source_sha256"}}', IMAGE]).stdout.strip()
    report = {
        "label": "DEV · TEST-SITE · real coordinator (Postgres) + real runtime containers + real agent processes",
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "duration_s": round(time.time() - started, 1),
        "parameters": {"ttl_s": TTL, "margin_s": MARGIN, "renew_every_s": EVERY, "heartbeat_ms": 250,
                       "agent_clock": "CLOCK_BOOTTIME" if F.CLOCK is not None else "monotonic (macOS host, DEV only)",
                       "runner_clock": "CLOCK_BOOTTIME (Docker VM), absolute grant deadlines",
                       "clock_map": {"offset_s": round(clock.offset, 3), "rtt_s": round(clock.rtt, 3),
                                     "rule": "lower bound of the host->VM offset: runner deadlines err early"},
                       "container_flags": "--cap-drop=ALL --read-only no-new-privileges seccomp=browser-userns internal network"},
        "host": {"platform": platform.platform(), "docker_boot_id": boot, "site_clock_offset_s": round(world.offset, 3)},
        "image": IMAGE, "image_id": image_id, "image_source_sha256": image_src, "network": ips,
        "scenarios": results,
        "tick_errors": world.tick_errors,
        "all_pass": all(r.get("pass") for r in results.values()),
    }
    path = OUT / "report.json"
    path.write_text(json.dumps(report, indent=2, default=str, ensure_ascii=False))
    (OUT / "report.json.sha256").write_text(hashlib.sha256(path.read_bytes()).hexdigest() + "  report.json\n")
    print(json.dumps({k: v.get("pass") for k, v in results.items()}))
    return 0 if report["all_pass"] else 1


if __name__ == "__main__":
    sys.exit(main())
