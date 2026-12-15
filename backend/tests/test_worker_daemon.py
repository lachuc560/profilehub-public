"""The worker daemon (M2-3): open -> running -> checkpoint -> close -> commit
-> stop proof -> Ready -> reopen from the committed full, through placement
commands, over both coordinator transports (in-process and the worker API).

Real Postgres + SeaweedFS; the container layer is a fake that still runs the
real staged restore (signed URLs, issued data keys, agent/restore.py guards)
and returns the receipt a clean runner close would write.
"""

from __future__ import annotations

import base64
import contextlib
import secrets
import tempfile
import threading
import time
import uuid
from pathlib import Path

import psycopg
import pytest
from fastapi.testclient import TestClient
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from profilehub.agent.clock import ClockMap, now_s
from profilehub.agent.config import WorkerConfig
from profilehub.agent.docker import ContainerState
from profilehub.agent.journal import Journal
from profilehub.agent.restore import open_with_key, plan_from_material, staged_restore
from profilehub.agent.worker import WorkerDaemon
from profilehub.api.worker_app import create_worker_app
from profilehub.config import Settings
from profilehub.coordinator import core, pipeline, placement, worker_ops
from profilehub.coordinator.client import DbCoordinator, HttpCoordinator
from profilehub.coordinator.store import ObjectStore, PresignedStore, Quarantine
from profilehub.engines.contract import canonical_sha256
from profilehub.services.common import store_secret

pytestmark = pytest.mark.db
BUILD = "camoufox@156.0.1-beta.36+a1"
FULL = "camoufox-profile/v1"
IDENTITY = {"engine": "camoufox", "engine_build_id": BUILD, "config_schema_version": 1, "target_os": "windows",
            "locale": "en-US", "timezone": "UTC", "geolocation": None, "payload": {"camou_config": {}}}


def _env(name):
    import os

    if os.environ.get(name):
        return os.environ[name]
    env = Path(__file__).resolve().parents[2] / ".dev" / "profilehub.env"
    for line in env.read_text().splitlines() if env.exists() else []:
        if line.startswith(name + "="):
            return line.split("=", 1)[1]
    return None


class FakeRuntimes:
    """Containers in memory; restore is the real staged restore."""

    def __init__(self, coord):
        self.coord = coord
        self.containers: dict[str, str] = {}
        self.material: dict[str, dict] = {}
        self.unpacked: dict[str, bytes] = {}
        self.overlays: dict[str, dict | None] = {}
        self.finished: list[str] = []
        self.kept: list[str] = []
        self.lock = threading.Lock()

    def image_digests(self):
        return {"camoufox": "sha256:fake"}

    def prepare(self, rid, material):
        self.material[str(rid)] = material

    def create(self, h):
        m = self.material[str(h.grant.runtime_id)]
        r = m["restore"]
        plan = plan_from_material(r)
        with PresignedStore(self.coord.presign) as st:
            def fetch(snap):
                return open_with_key(st.get(snap["object_key"]), snap, dek=r["keys"][str(snap["snapshot_id"])],
                                     workspace_id=r["workspace_id"], profile_id=plan.profile_id,
                                     identity_version=plan.identity_version)

            def unpack(tar):
                self.unpacked[str(h.grant.runtime_id)] = tar
                return {"build": BUILD, "clean_close": plan.full["receipt"]}

            out = staged_restore(plan, fetch=fetch, prepare_empty=lambda: None, unpack=unpack, discard=lambda: None,
                                 expect_identity=m["identity_checksum"])
        self.overlays[str(h.grant.runtime_id)] = out.get("overlay_spec")
        with self.lock:
            self.containers[h.name] = "created"

    def start(self, h, grant):
        with self.lock:
            self.containers[h.name] = "running"
        return True

    def push_grant(self, h, grant):
        return self.containers.get(h.name) == "running"

    def inspect(self, name):
        st = self.containers.get(name)
        return {None: ContainerState.ABSENT, "running": ContainerState.RUNNING}.get(st, ContainerState.STOPPED)

    def kill(self, name):
        if name not in self.containers:
            return "absent"
        self.containers[name] = "exited"
        return "killed"

    def remove(self, name):
        return "removed" if self.containers.pop(name, None) else "absent"

    def list_managed(self, worker_id):
        return [(n, n.removeprefix("ph-rt-")) for n in self.containers]

    def close(self, h):
        self.containers[h.name] = "exited"
        return {"clean": True}

    def pack(self, h, expected):
        m = self.material[str(h.grant.runtime_id)]
        receipt = {"receipt_version": 1, "clean": True, **expected, "engine": m["engine"], "build": m["engine_build_id"],
                   "reason": "requested"}
        return b"profile-tar-" + str(h.grant.runtime_id).encode(), {"clean_close": receipt}

    def export_overlay(self, h):
        return {"cookies": [], "origins": [{"origin": "http://a.test", "localStorage": [{"name": "k", "value": "v"}]}]}

    def finish(self, rid, keep_volume=False):
        self.finished.append(str(rid))
        if keep_volume:
            self.kept.append(str(rid))

    def generate_identity(self, engine, request):
        """What runtime/gen_identity.py returns, minus the checksum; `self.lie` bends one field."""
        ident = {"engine": engine, "engine_build_id": BUILD, "config_schema_version": 1,
                 "target_os": request["target_os"], "locale": request["locale"], "timezone": request["timezone"],
                 "geolocation": request.get("geolocation"),
                 "payload": {"camou_config": {"seed": uuid.uuid4().hex}, "audio": {"max": 3.4028234663852886e+38}}}
        return {**ident, **getattr(self, "lie", {})}


@pytest.fixture(scope="module")
def env(database, tmp_path_factory):
    endpoint = _env("PROFILEHUB_S3_ENDPOINT")
    if not endpoint:
        pytest.skip("no S3 endpoint configured")
    store = ObjectStore(endpoint, _env("PROFILEHUB_S3_ACCESS_KEY"), _env("PROFILEHUB_S3_SECRET_KEY"),
                        f"ph-wd-{secrets.token_hex(4)}")
    store.ensure_bucket()
    key_file = tmp_path_factory.mktemp("k") / "master.key"
    key_file.write_text(base64.b64encode(database["key"]).decode())
    key_file.chmod(0o600)
    app = create_worker_app(Settings(database_url=database["url"], master_key_file=key_file, environment="test"),
                            store=store, scheduler=False)
    http = TestClient(app, base_url="http://worker-api")
    http.__enter__()

    @contextlib.contextmanager
    def tx():
        with psycopg.connect(database["url"], row_factory=dict_row) as conn, conn.transaction():
            yield conn

    yield {"tx": tx, "store": store, "http": http, "ws": database["workspace_id"], "key": database["key"]}
    http.__exit__(None, None, None)


def coordinator(env, transport, worker_id):
    if transport == "db":
        return DbCoordinator(env["tx"], master_key=env["key"], store=env["store"], worker_id=worker_id)
    with env["tx"]() as c:
        token = worker_ops.create_credential(c, worker_id)
    return HttpCoordinator("http://worker-api", token, http=env["http"])


def ready_profile(env) -> tuple[uuid.UUID, uuid.UUID]:
    tx = env["tx"]
    with tx() as c:
        op_id = c.execute("""INSERT INTO operator (workspace_id, email, name, role, password_hash) VALUES
                             (%s, %s, 'Staff', 'staff', 'x') RETURNING id""",
                          (env["ws"], f"d-{uuid.uuid4().hex[:6]}@example.test")).fetchone()["id"]
        secret = store_secret(c, env["ws"], "proxy_password", "proxy-test-password")
        proxy = c.execute("""INSERT INTO proxy (workspace_id, label, protocol, host, port, username, password_secret_id)
                             VALUES (%s, 'p', 'http', %s, 3128, 'u', %s) RETURNING id""",
                          (env["ws"], f"proxy-{uuid.uuid4().hex[:6]}.test", secret)).fetchone()["id"]
        pid = c.execute(
            """INSERT INTO browser_profile (workspace_id, name, engine, engine_build_id, target_os, identity_request,
                   lifecycle_state, pending_operation, current_identity_version, proxy_id)
               VALUES (%s, %s, 'camoufox', %s, 'windows', %s, 'maintenance', 'initial', 1, %s) RETURNING id""",
            (env["ws"], f"wd-{uuid.uuid4().hex[:8]}", BUILD, Jsonb({}), proxy)).fetchone()["id"]
        c.execute("""INSERT INTO identity_version (profile_id, version, engine, engine_build_id, config_schema_version,
                         target_os, locale, timezone, payload, checksum, identity_hash, reason)
                     VALUES (%s, 1, 'camoufox', %s, 1, 'windows', 'en-US', 'UTC', %s, %s, %s, 'create')""",
                  (pid, BUILD, Jsonb(IDENTITY["payload"]), canonical_sha256(IDENTITY), f"wd-{pid}"))
        op, _ = core.begin_maintenance(c, pid, "initial")
    pipeline.export_and_commit(DbCoordinator(tx), env["store"], Quarantine(Path(tempfile.mkdtemp())),
                               master_key=env["key"], workspace_id=env["ws"], profile_id=pid, operation_id=op,
                               plaintext=b"", fmt="initial-empty/v1", engine="camoufox", engine_build_id=BUILD,
                               identity_version=1)
    return pid, op_id


def daemon_for(env, transport, tmp_path) -> tuple[WorkerDaemon, FakeRuntimes, str]:
    wid = f"w-{transport}-{uuid.uuid4().hex[:4]}"
    coord = coordinator(env, transport, wid)
    fake = FakeRuntimes(coord)
    cfg = WorkerConfig(worker_id=wid, worker_class="dev", arch="arm64", coordinator_url="http://worker-api",
                       token_file=tmp_path / "t", state_dir=tmp_path / "state", images={"camoufox": "img"},
                       platforms={"camoufox": "linux/arm64"}, proxy_network="net", deployment="dev",
                       preflight_url="http://site/_egress", preflight_scope="dev_fixture")
    d = WorkerDaemon(cfg, coord, fake, clock=ClockMap(lambda: (now_s(), "boot-W"), samples=1),
                     journal=Journal(tmp_path / f"journal-{wid}"), margin_s=4.0, renew_every_s=1.0)
    d.boot()
    with env["tx"]() as c:
        w = c.execute("SELECT capacity_slots, image_digests FROM worker WHERE id = %s", (wid,)).fetchone()
    assert w["capacity_slots"] == cfg.capacity_slots and w["image_digests"] == {"camoufox": "sha256:fake"}
    with env["tx"]() as c:  # this test's worker only
        c.execute("UPDATE worker SET last_seen_at = now() - interval '1 hour' WHERE id <> %s", (wid,))
        c.execute("UPDATE runtime_request SET state = 'cancelled' WHERE state = 'queued'")
        c.execute("""UPDATE browser_profile SET deleted_at = now() WHERE lifecycle_state = 'maintenance'
                     AND pending_operation = 'initial' AND current_identity_version IS NULL AND deleted_at IS NULL""")
    return d, fake, wid


def drain(d: WorkerDaemon) -> list[dict]:
    out = []
    for cmd in d.coord.poll(0):
        out.append(d.handle(cmd))
        d.coord.ack(cmd["id"], out[-1])
    return out


def profile(env, pid) -> dict:
    with env["tx"]() as c:
        return c.execute("SELECT * FROM browser_profile WHERE id = %s", (pid,)).fetchone()


@pytest.mark.parametrize("transport", ["db", "http"])
def test_open_checkpoint_close_and_reopen_through_the_daemon(env, tmp_path, transport):
    d, fake, wid = daemon_for(env, transport, tmp_path)
    pid, staff = ready_profile(env)
    with env["tx"]() as c:
        placed = placement.request_open(c, pid, staff, allow_experimental=True)
    rid = placed["runtime"]["id"]
    assert drain(d) == [{"started": True}]
    # r0 is the typed empty initial state: nothing to unpack (the restore checked it decrypts to b"").
    assert profile(env, pid)["lifecycle_state"] == "running" and str(rid) not in fake.unpacked
    assert d.on_checkpoint(rid)["rev"] == 1  # overlay on r0
    with env["tx"]() as c:
        placement.request_close(c, pid, staff, False)
    [stopped] = drain(d)
    assert stopped == {"state": "ready", "withheld": None, "committed_rev": 2}
    p = profile(env, pid)
    assert p["lifecycle_state"] == "ready" and p["head_session_rev"] == 2 and str(rid) in fake.finished
    with env["tx"]() as c:
        rt = c.execute("SELECT data_state, requested_by FROM runtime WHERE id = %s", (rid,)).fetchone()
        snap = c.execute("""SELECT s.format, s.receipt FROM session_revision r JOIN session_snapshot s
                            ON s.snapshot_id = r.snapshot_id WHERE r.profile_id = %s AND r.rev = 2""", (pid,)).fetchone()
    assert rt["data_state"] == "final_committed" and rt["requested_by"] == staff
    assert snap["format"] == FULL and snap["receipt"]["runtime_id"] == str(rid)
    # Reopen: the new runtime restores the full r2 the first one committed.
    with env["tx"]() as c:
        rid2 = placement.request_open(c, pid, staff, allow_experimental=True)["runtime"]["id"]
    assert drain(d) == [{"started": True}]
    assert fake.unpacked[str(rid2)] == b"profile-tar-" + str(rid).encode()
    with env["tx"]() as c:
        placement.request_close(c, pid, staff, False)
    assert drain(d)[0]["state"] == "ready"
    d.agent.shutdown()


def test_a_start_whose_launch_is_refused_is_proven_at_once(env, tmp_path):
    d, fake, wid = daemon_for(env, "http", tmp_path)
    pid, staff = ready_profile(env)
    with env["tx"]() as c:
        rid = placement.request_open(c, pid, staff, allow_experimental=True)["runtime"]["id"]
        c.execute("UPDATE browser_profile SET proxy_id = NULL WHERE id = %s", (pid,))  # proxy removed meanwhile
    [res] = drain(d)
    assert res["started"] is False and res["reason"] == "proxy_required"
    assert fake.containers == {}  # nothing was ever created
    with env["tx"]() as c:
        r = c.execute("SELECT stop_confirmed_at, data_state FROM runtime WHERE id = %s", (rid,)).fetchone()
    assert r["stop_confirmed_at"] is not None and r["data_state"] == "never_started"
    assert profile(env, pid)["lifecycle_state"] == "ready"
    d.agent.shutdown()


def test_a_redelivered_start_after_the_stop_does_nothing(env, tmp_path):
    d, fake, wid = daemon_for(env, "http", tmp_path)
    pid, staff = ready_profile(env)
    with env["tx"]() as c:
        placement.request_open(c, pid, staff, allow_experimental=True)
    [cmd] = d.coord.poll(0)
    assert d.handle(cmd) == {"started": True}
    with env["tx"]() as c:
        placement.request_close(c, pid, staff, False)
    [stop] = d.coord.poll(0)  # a delivered, unacknowledged command is not offered again right away
    assert stop["kind"] == "stop"
    d.coord.ack(stop["id"], d.handle(stop))
    with env["tx"]() as c:  # ... but it is after the redelivery delay (a worker restart, a lost ack)
        c.execute("UPDATE worker_command SET delivered_at = now() - interval '1 hour' WHERE id = %s", (cmd["id"],))
    again = d.coord.poll(0)
    assert [c["id"] for c in again] == [cmd["id"]]
    assert d.handle(again[0])["started"] is False and fake.containers == {}  # its lease is gone: nothing runs
    d.agent.shutdown()


# --- M2-4: a new profile's identity and r0 through a worker ---------------------------------


def test_a_stop_after_the_agent_lost_the_session_still_keeps_its_volume(env, tmp_path):
    """Item 1 (review 20/11): a restart empties `running`, and the old code then deleted
    the working directory of a session that was never committed — losing the cookies."""
    d, fake, wid = daemon_for(env, "http", tmp_path)
    pid, staff = ready_profile(env)
    with env["tx"]() as c:
        rid = placement.request_open(c, pid, staff, allow_experimental=True)["runtime"]["id"]
    assert drain(d) == [{"started": True}]
    d.running.pop(rid)  # what a restart does to the in-memory map
    res = d.on_stop(rid)
    assert res["committed_rev"] is None
    assert str(rid) in fake.kept, "a session that was never committed must keep its volume"
    with env["tx"]() as c:
        rt = c.execute("SELECT data_state FROM runtime WHERE id = %s", (rid,)).fetchone()
    assert rt["data_state"] == "dirty"
    d.agent.shutdown()


def test_a_restarted_agent_records_the_volume_it_could_not_commit(env, tmp_path):
    """reconcile proves the stop of what the previous boot left behind; the volume of a
    runtime that never reached final_committed must be recorded, not silently dropped."""
    d, fake, wid = daemon_for(env, "http", tmp_path)
    pid, staff = ready_profile(env)
    with env["tx"]() as c:
        rid = placement.request_open(c, pid, staff, allow_experimental=True)["runtime"]["id"]
    assert drain(d) == [{"started": True}]
    d.agent.shutdown()
    # The agent comes back as a new boot: nothing in memory, only the journal and the coordinator.
    d2 = WorkerDaemon(d.cfg, d.coord, fake, clock=ClockMap(lambda: (now_s(), "boot-W2"), samples=1),
                      journal=Journal(tmp_path / f"journal-{wid}-2"), margin_s=4.0, renew_every_s=1.0)
    d2.boot()
    d2.agent.reconcile()
    assert str(rid) in fake.kept, "reconcile must record the volume it cannot commit"
    with env["tx"]() as c:
        rt = c.execute("SELECT stop_confirmed_at, data_state FROM runtime WHERE id = %s", (rid,)).fetchone()
    assert rt["stop_confirmed_at"] is not None and rt["data_state"] == "dirty"
    d2.agent.shutdown()


def waiting_profile(env) -> uuid.UUID:
    """As services.profiles.create leaves it: maintenance / initial, waiting for a worker."""
    with env["tx"]() as c:
        return c.execute(
            """INSERT INTO browser_profile (workspace_id, name, engine, engine_build_id, target_os, identity_request,
                   lifecycle_state, pending_operation, state_reason)
               VALUES (%s, %s, 'camoufox', %s, 'windows', %s, 'maintenance', 'initial', 'waiting_for_worker')
               RETURNING id""",
            (env["ws"], f"new-{uuid.uuid4().hex[:8]}", BUILD,
             Jsonb({"target_os": "windows", "locale": "vi-VN", "timezone": "Asia/Ho_Chi_Minh",
                    "geolocation": {"latitude": 10.78, "longitude": 106.7, "accuracy": 50.0}}))).fetchone()["id"]


@pytest.mark.parametrize("transport", ["db", "http"])
def test_a_new_profile_gets_its_identity_and_r0_from_a_worker(env, tmp_path, transport):
    d, fake, wid = daemon_for(env, transport, tmp_path)
    pid = waiting_profile(env)
    out = placement.tick(env["tx"], allow_experimental=True)
    assert out["identity_jobs"] >= 1
    results = drain(d)
    assert {"rev": 0} in results
    p = profile(env, pid)
    assert p["lifecycle_state"] == "ready" and p["head_session_rev"] == 0 and p["state_reason"] is None


def test_desktop_window_exit_triggers_auto_stop_and_ready(env, tmp_path):
    d, fake, wid = daemon_for(env, "http", tmp_path)
    pid, _staff, rid = _open_running(env, d, tmp_path)
    fake.has_exited = lambda h: True
    stop_ev = threading.Event()
    th = threading.Thread(target=d._checkpoints, args=(stop_ev,), daemon=True)
    th.start()
    try:
        deadline = time.monotonic() + 6.0
        while rid in d.running and time.monotonic() < deadline:
            time.sleep(0.1)
    finally:
        stop_ev.set()
        th.join(timeout=3.0)
    assert rid not in d.running
    p = profile(env, pid)
    assert p["lifecycle_state"] == "ready" and p["head_session_rev"] == 1
    d.agent.shutdown()
    with env["tx"]() as c:
        from profilehub.coordinator.identity import load_identity

        identity, checksum, version = load_identity(c, pid)
    assert identity["locale"] == "vi-VN" and identity["payload"]["audio"]["max"] == 3.4028234663852886e+38
    assert version == 1 and checksum == canonical_sha256(identity)
    d.agent.shutdown()


@pytest.mark.parametrize("lie,field", [({"locale": "en-US"}, "locale"), ({"timezone": "UTC"}, "timezone"),
                                        ({"engine_build_id": "camoufox@0+a0"}, "engine_build_id")])
def test_an_identity_that_is_not_what_was_asked_is_refused(env, tmp_path, lie, field):
    d, fake, wid = daemon_for(env, "http", tmp_path)
    fake.lie = lie
    pid = waiting_profile(env)
    placement.tick(env["tx"], allow_experimental=True)
    [res] = [r for r in drain(d) if "error" in r]
    assert "identity_mismatch" in res["error"] or "identity_invalid" in res["error"]
    p = profile(env, pid)
    assert p["lifecycle_state"] == "maintenance" and p["current_identity_version"] is None
    d.agent.shutdown()


def test_only_the_worker_given_the_job_can_submit(env, tmp_path):
    d, fake, wid = daemon_for(env, "http", tmp_path)
    other = coordinator(env, "http", "w-intruder")
    pid = waiting_profile(env)
    placement.tick(env["tx"], allow_experimental=True)
    ident = fake.generate_identity("camoufox", {"target_os": "windows", "locale": "vi-VN", "timezone": "Asia/Ho_Chi_Minh",
                                                "geolocation": {"latitude": 10.78, "longitude": 106.7, "accuracy": 50.0}})
    with pytest.raises(core.CoordinatorError) as e:
        other.submit_identity(pid, ident)
    assert e.value.code == "job_not_found"
    assert profile(env, pid)["current_identity_version"] is None
    d.agent.shutdown()


# --- regressions from the M2 code review --------------------------------------------------------


def _open_running(env, d, tmp_path):
    pid, staff = ready_profile(env)
    with env["tx"]() as c:
        rid = placement.request_open(c, pid, staff, allow_experimental=True)["runtime"]["id"]
    assert drain(d) == [{"started": True}]
    return pid, staff, rid


def _close(env, pid, staff):
    with env["tx"]() as c:
        placement.request_close(c, pid, staff, False)


def test_f1_a_stuck_checkpoint_never_turns_the_close_unclean(env, tmp_path, monkeypatch):
    """Review finding 1: a checkpoint whose commit failed left its operation open;
    the close was refused (pipeline_busy), went unclean and the volume was deleted."""
    d, fake, wid = daemon_for(env, "http", tmp_path)
    pid, staff, rid = _open_running(env, d, tmp_path)
    real = pipeline.export_and_commit

    def store_down_once(*a, **kw):
        monkeypatch.setattr(pipeline, "export_and_commit", real)
        raise RuntimeError("store unreachable")

    monkeypatch.setattr(pipeline, "export_and_commit", store_down_once)
    with pytest.raises(RuntimeError):
        d.on_checkpoint(rid)
    stuck = d.running[rid].pending_checkpoint[0]
    _close(env, pid, staff)
    [res] = drain(d)
    assert res["state"] == "ready" and res["committed_rev"] == 1 and str(rid) not in fake.kept
    with env["tx"]() as c:
        assert c.execute("SELECT state FROM checkpoint_operation WHERE operation_id = %s",
                         (stuck,)).fetchone()["state"] == "abandoned"
    d.agent.shutdown()


def test_f1_a_failed_overlay_export_opens_nothing(env, tmp_path):
    d, fake, wid = daemon_for(env, "http", tmp_path)
    pid, staff, rid = _open_running(env, d, tmp_path)

    def broken(h):
        raise RuntimeError("page busy")

    fake.export_overlay = broken
    with pytest.raises(RuntimeError):
        d.on_checkpoint(rid)
    with env["tx"]() as c:
        assert c.execute("SELECT count(*) AS n FROM checkpoint_operation WHERE runtime_id = %s",
                         (rid,)).fetchone()["n"] == 0
    d.agent.shutdown()


def test_f2_a_close_commit_is_retried_then_the_profile_is_ready(env, tmp_path, monkeypatch):
    d, fake, wid = daemon_for(env, "http", tmp_path)
    d.retry_backoff_s = 0
    pid, staff, rid = _open_running(env, d, tmp_path)
    real, calls = pipeline.export_and_commit, []

    def flaky(*a, **kw):
        calls.append(1)
        if len(calls) <= 2:
            raise RuntimeError("store hiccup")
        return real(*a, **kw)

    monkeypatch.setattr(pipeline, "export_and_commit", flaky)
    _close(env, pid, staff)
    [res] = drain(d)
    assert res["state"] == "ready" and res["committed_rev"] == 1 and len(calls) == 3
    d.agent.shutdown()


def test_f2_a_close_that_cannot_commit_keeps_the_volume_and_proves_the_stop(env, tmp_path, monkeypatch):
    d, fake, wid = daemon_for(env, "http", tmp_path)
    d.retry_backoff_s = 0
    pid, staff, rid = _open_running(env, d, tmp_path)

    def down(*a, **kw):
        raise RuntimeError("store down")

    monkeypatch.setattr(pipeline, "export_and_commit", down)
    _close(env, pid, staff)
    [res] = drain(d)
    assert res["state"] == "recovery_required" and res["committed_rev"] is None
    assert str(rid) in fake.kept  # the session's volume is not deleted
    d.agent.shutdown()


def test_f2_any_start_failure_ends_in_a_stop_proof(env, tmp_path):
    d, fake, wid = daemon_for(env, "http", tmp_path)

    def boom(rid, material):
        raise RuntimeError("docker volume create failed")

    fake.prepare = boom
    pid, staff = ready_profile(env)
    with env["tx"]() as c:
        rid = placement.request_open(c, pid, staff, allow_experimental=True)["runtime"]["id"]
    [res] = drain(d)
    assert res["started"] is False and "docker volume" in res["reason"]
    with env["tx"]() as c:
        assert c.execute("SELECT stop_confirmed_at FROM runtime WHERE id = %s", (rid,)).fetchone()["stop_confirmed_at"]
    assert profile(env, pid)["lifecycle_state"] == "ready"  # never granted: nothing ran
    d.agent.shutdown()


def test_f2_a_stop_without_a_proof_is_not_acknowledged(env, tmp_path):
    d, fake, wid = daemon_for(env, "http", tmp_path)
    pid, staff, rid = _open_running(env, d, tmp_path)
    fake.inspect = lambda name: ContainerState.UNKNOWN  # Docker does not answer
    _close(env, pid, staff)
    [cmd] = d.coord.poll(0)
    assert d.handle(cmd) == {"retry": True}
    with env["tx"]() as c:
        assert c.execute("SELECT acked_at FROM worker_command WHERE id = %s", (cmd["id"],)).fetchone()["acked_at"] is None
    d.agent.shutdown()


def test_f4_a_lost_ack_is_repeated_without_running_the_command_again(env, tmp_path):
    d, fake, wid = daemon_for(env, "http", tmp_path)
    pid, staff = ready_profile(env)
    with env["tx"]() as c:
        placement.request_open(c, pid, staff, allow_experimental=True)
    [cmd] = d.coord.poll(0)
    real_ack, starts = d.coord.ack, []
    d.coord.ack = lambda *a: (_ for _ in ()).throw(RuntimeError("network"))
    d._ack = lambda cid, result: None  # the ack is lost
    with d._lock:
        d._handling.add(cmd["id"])
    d._dispatch(cmd)
    assert d._results[cmd["id"]] == {"started": True}
    d.coord.ack = real_ack
    del d._ack
    d.on_start = lambda payload: starts.append(payload)  # must not run again
    with env["tx"]() as c:
        c.execute("UPDATE worker_command SET delivered_at = now() - interval '1 hour' WHERE id = %s", (cmd["id"],))
    stop = threading.Event()
    t = threading.Thread(target=d.run, args=(stop, 0.2), daemon=True)
    t.start()
    for _ in range(50):
        with env["tx"]() as c:
            if c.execute("SELECT acked_at FROM worker_command WHERE id = %s", (cmd["id"],)).fetchone()["acked_at"]:
                break
        time.sleep(0.1)
    stop.set()
    with env["tx"]() as c:
        row = c.execute("SELECT acked_at, result FROM worker_command WHERE id = %s", (cmd["id"],)).fetchone()
    assert row["acked_at"] is not None and row["result"] == {"started": True} and starts == []
    d.agent.shutdown()


def test_f9_identity_jobs_are_reassigned_bounded_and_r0_survives_a_lapsed_lease(env, tmp_path):
    from profilehub.coordinator import initial

    d, fake, wid = daemon_for(env, "http", tmp_path)
    pid = waiting_profile(env)
    placement.tick(env["tx"], allow_experimental=True)
    with env["tx"]() as c:  # the worker died with the job: it times out and is given again
        c.execute("""UPDATE worker_command SET created_at = now() - interval '1 hour'
                     WHERE kind = 'identity' AND payload->>'profile_id' = %s""", (str(pid),))
        assert initial.expire_stale_jobs(c) == 1
        c.execute("""UPDATE worker_command SET acked_at = now() - interval '1 hour'
                     WHERE kind = 'identity' AND payload->>'profile_id' = %s""", (str(pid),))
    assert placement.tick(env["tx"], allow_experimental=True)["identity_jobs"] == 1
    # Three failed attempts: the profile says so instead of retrying forever.
    with env["tx"]() as c:
        for _ in range(3):
            c.execute("""INSERT INTO worker_command (worker_id, kind, payload, acked_at, result)
                         VALUES (%s, 'identity', %s, now() - interval '1 hour', '{"error": "x"}')""",
                      (wid, Jsonb({"profile_id": str(pid)})))
        c.execute("""UPDATE worker_command SET acked_at = now(), result = '{"error": "x"}'
                     WHERE kind = 'identity' AND acked_at IS NULL AND payload->>'profile_id' = %s""", (str(pid),))
    placement.tick(env["tx"], allow_experimental=True)
    assert profile(env, pid)["state_reason"] == "identity_failed"
    d.agent.shutdown()


def test_f9_r0_after_the_initial_lease_lapsed_commits_through_a_recovery_attempt(env, tmp_path):
    from profilehub.coordinator import initial

    pid = waiting_profile(env)
    wid = f"w-r0-{uuid.uuid4().hex[:4]}"
    with env["tx"]() as c:
        c.execute("INSERT INTO worker (id, worker_class, arch, boot_id) VALUES (%s, 'dev', 'arm64', 'b')", (wid,))
        c.execute("INSERT INTO worker_command (worker_id, kind, payload) VALUES (%s, 'identity', %s)",
                  (wid, Jsonb({"profile_id": str(pid)})))
        ident = FakeRuntimes(None).generate_identity("camoufox", {"target_os": "windows", "locale": "vi-VN",
            "timezone": "Asia/Ho_Chi_Minh", "geolocation": {"latitude": 10.78, "longitude": 106.7, "accuracy": 50.0}})
        op = initial.accept_identity(c, wid, pid, ident)
    qdir = tmp_path / "coord-q"
    real_put = env["store"].put_verified
    env["store"].put_verified = lambda *a: (_ for _ in ()).throw(RuntimeError("store down"))
    try:
        with pytest.raises(RuntimeError):
            initial.commit_r0(env["tx"], env["store"], qdir, env["key"], pid, op)
    finally:
        env["store"].put_verified = real_put
    with env["tx"]() as c:  # the store stayed down past the lease
        c.execute("UPDATE checkpoint_operation SET created_at = now() - interval '1 hour' WHERE operation_id = %s", (op,))
        c.execute("UPDATE profile_lease SET expires_at = now() - interval '1 second' WHERE profile_id = %s", (pid,))
        core.expire_leases(c)
    assert profile(env, pid)["lifecycle_state"] == "recovery_required"
    assert initial.finish_pending_r0(env["tx"], env["store"], qdir, env["key"]) == 1
    p = profile(env, pid)
    assert p["lifecycle_state"] == "ready" and p["head_session_rev"] == 0 and p["state_reason"] is None


def test_desktop_window_exit_triggers_auto_stop_and_ready(env, tmp_path):
    d, fake, wid = daemon_for(env, "http", tmp_path)
    pid, _staff, rid = _open_running(env, d, tmp_path)
    fake.has_exited = lambda h: True
    stop_ev = threading.Event()
    th = threading.Thread(target=d._checkpoints, args=(stop_ev,), daemon=True)
    th.start()
    try:
        deadline = time.monotonic() + 6.0
        while rid in d.running and time.monotonic() < deadline:
            time.sleep(0.1)
    finally:
        stop_ev.set()
        th.join(timeout=3.0)
    assert rid not in d.running
    p = profile(env, pid)
    assert p["lifecycle_state"] == "ready" and p["head_session_rev"] == 1
    d.agent.shutdown()
