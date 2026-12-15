"""The worker channel (ADR-005, M2-1): token auth, per-worker isolation,
per-operation data keys, signed URLs, restore material and commands.

Real Postgres + real S3 API (SeaweedFS). The worker app runs in-process
(FastAPI TestClient); HttpCoordinator talks to it exactly as an agent would.
The worker side never receives the master key or a store credential.
"""

from __future__ import annotations

import base64
import contextlib
import hashlib
import secrets
import tempfile
import time
import uuid
from pathlib import Path

import httpx
import psycopg
import pytest
from fastapi.testclient import TestClient
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from profilehub.agent.restore import open_with_key, plan_from_material, staged_restore
from profilehub.api.worker_app import create_worker_app
from profilehub.config import Settings
from profilehub.coordinator import core, pipeline, worker_ops
from profilehub.coordinator.client import CoordinatorUnavailable, DbCoordinator, HttpCoordinator, WorkerUnauthorized
from profilehub.coordinator.store import ObjectStore, PresignedStore, Quarantine, StoreError, open_snapshot

pytestmark = pytest.mark.db

BUILD = "camoufox@156.0.1-beta.36+a1"
FULL, OVERLAY = "camoufox-profile/v1", "storage-state/v1"
IDENTITY_CHECKSUM = "c" * 64


def _env(name: str) -> str | None:
    import os

    if os.environ.get(name):
        return os.environ[name]
    env = Path(__file__).resolve().parents[2] / ".dev" / "profilehub.env"
    if env.exists():
        for line in env.read_text().splitlines():
            if line.startswith(name + "="):
                return line.split("=", 1)[1]
    return None


@pytest.fixture(scope="module")
def store():
    endpoint = _env("PROFILEHUB_S3_ENDPOINT")
    if not endpoint:
        pytest.skip("no S3 endpoint configured")
    s = ObjectStore(endpoint, _env("PROFILEHUB_S3_ACCESS_KEY"), _env("PROFILEHUB_S3_SECRET_KEY"),
                    f"ph-wch-{secrets.token_hex(4)}")
    s.ensure_bucket()
    return s


@pytest.fixture(scope="module")
def world(database, store, tmp_path_factory):
    key_file = tmp_path_factory.mktemp("wkeys") / "master.key"
    key_file.write_text(base64.b64encode(database["key"]).decode())
    key_file.chmod(0o600)
    settings = Settings(database_url=database["url"], master_key_file=key_file, environment="test")
    app = create_worker_app(settings, store=store, scheduler=False)
    client = TestClient(app, base_url="http://worker-api")
    client.__enter__()

    @contextlib.contextmanager
    def tx():
        with psycopg.connect(database["url"], row_factory=dict_row) as conn, conn.transaction():
            yield conn

    tokens = {}
    with tx() as c:
        for w in ("w-a", "w-b"):
            tokens[w] = worker_ops.create_credential(c, w)
    yield {"tx": tx, "http": client, "tokens": tokens, "ws": database["workspace_id"], "key": database["key"],
           "store": store}
    client.__exit__(None, None, None)


def coord(world, worker="w-a") -> HttpCoordinator:
    return HttpCoordinator("http://worker-api", world["tokens"][worker], http=world["http"])


def online(world, worker="w-a") -> HttpCoordinator:
    c = coord(world, worker)
    c.register_worker(worker, "dev", "arm64", "boot-1", "agent-1")
    c.reconcile_held(worker, "boot-1", "agent-1")
    return c


def ready_profile(world) -> uuid.UUID:
    """A Ready profile with a real, sealed r0 (maintenance runs on the coordinator side)."""
    tx = world["tx"]
    with tx() as c:
        pid = c.execute(
            """INSERT INTO browser_profile (workspace_id, name, engine, engine_build_id, target_os, identity_request,
                   lifecycle_state, pending_operation, current_identity_version)
               VALUES (%s, %s, 'camoufox', %s, 'windows', %s, 'maintenance', 'initial', 1) RETURNING id""",
            (world["ws"], f"wch-{uuid.uuid4().hex[:8]}", BUILD, Jsonb({}))).fetchone()["id"]
        c.execute("""INSERT INTO identity_version (profile_id, version, engine, engine_build_id, config_schema_version,
                         target_os, locale, timezone, payload, checksum, identity_hash, reason)
                     VALUES (%s, 1, 'camoufox', %s, 1, 'windows', 'en-US', 'UTC', %s, %s, %s, 'create')""",
                  (pid, BUILD, Jsonb({}), IDENTITY_CHECKSUM, f"wch-{pid}"))
        op, _ = core.begin_maintenance(c, pid, "initial")
    pipeline.export_and_commit(DbCoordinator(tx), world["store"], Quarantine(Path(tempfile.mkdtemp())),
                               master_key=world["key"], workspace_id=world["ws"], profile_id=pid, operation_id=op,
                               plaintext=b"", fmt="initial-empty/v1", engine="camoufox", engine_build_id=BUILD,
                               identity_version=1)
    return pid


def running(world, pid, worker="w-a") -> core.Grant:
    with world["tx"]() as c:
        g = core.acquire_runtime(c, pid, worker)
    c = coord(world, worker)
    assert c.renew(g.runtime_id, g.fencing_token, g.worker_boot_id, 1).accepted
    c.activate(g.runtime_id, g.fencing_token)
    return g


def receipt(g) -> dict:
    return {"receipt_version": 1, "clean": True, "runtime_id": str(g.runtime_id), "profile_id": str(g.profile_id),
            "fencing_token": g.fencing_token, "boot_id": g.worker_boot_id, "engine": "camoufox", "build": BUILD,
            "identity_checksum": IDENTITY_CHECKSUM, "reason": "requested"}


def export_via_worker(world, c: HttpCoordinator, g, op, data: bytes, fmt: str, tmp_path, **kw) -> core.CommitResult:
    """Exactly the worker's path: no master key, signed URLs only."""
    return pipeline.export_and_commit(c, PresignedStore(c.presign), Quarantine(tmp_path / f"q-{op}"), master_key=None,
                                      workspace_id=world["ws"], profile_id=g.profile_id, operation_id=op,
                                      plaintext=data, fmt=fmt, engine="camoufox", engine_build_id=BUILD,
                                      identity_version=1, **kw)


# --- authentication -----------------------------------------------------------------------


def test_requests_without_a_valid_token_are_refused(world):
    http = world["http"]
    for headers in ({}, {"Authorization": "Bearer nope"}, {"Authorization": "Bearer phw_" + "x" * 43},
                    {"Authorization": "Basic " + world["tokens"]["w-a"]}):
        r = http.post("/worker/v1/poll", json={"wait_s": 0}, headers=headers)
        assert r.status_code == 401 and r.json()["error"]["code"] == "unauthorized"
    with pytest.raises(WorkerUnauthorized):
        HttpCoordinator("http://worker-api", "phw_bad", http=http).poll(0)


def test_a_revoked_token_stops_working(world):
    with world["tx"]() as c:
        token = worker_ops.create_credential(c, "w-revoke")
    c2 = HttpCoordinator("http://worker-api", token, http=world["http"])
    c2.register_worker("w-revoke", "dev", "arm64", "boot-1", "agent-1")
    with world["tx"]() as c:
        assert worker_ops.revoke_credentials(c, "w-revoke") == 1
    with pytest.raises(WorkerUnauthorized):
        c2.poll(0)


def test_only_the_hash_of_a_token_is_stored(world):
    with world["tx"]() as c:
        rows = c.execute("SELECT token_sha256 FROM worker_credential WHERE worker_id = 'w-a'").fetchall()
    token = world["tokens"]["w-a"]
    assert [r["token_sha256"] for r in rows] == [hashlib.sha256(token.encode()).hexdigest()]
    assert all(token not in str(r) for r in rows)


def test_a_token_cannot_speak_for_another_worker(world):
    with pytest.raises(core.CoordinatorError) as e:
        coord(world, "w-a").register_worker("w-b", "dev", "arm64", "boot-1", "agent-1")
    assert e.value.code == "worker_mismatch"


# --- isolation between workers ----------------------------------------------------------


def test_a_worker_cannot_touch_another_workers_runtime(world, tmp_path):
    online(world, "w-a")
    b = online(world, "w-b")
    pid = ready_profile(world)
    g = running(world, pid, "w-a")
    calls = [
        lambda: b.renew(g.runtime_id, g.fencing_token, g.worker_boot_id, 2),
        lambda: b.activate(g.runtime_id, g.fencing_token),
        lambda: b.mark_fenced(g.runtime_id, "x"),
        lambda: b.revoke_start(g.runtime_id),
        lambda: b.confirm_stop(g.runtime_id, {"kind": "same_boot", "worker_id": "w-b"}),
        lambda: b.begin_snapshot_operation(g.runtime_id, g.fencing_token, "checkpoint"),
        lambda: b.restore_material(g.runtime_id),
    ]
    for call in calls:
        with pytest.raises(core.CoordinatorError) as e:
            call()
        assert e.value.code == "runtime_not_found"
    a = coord(world, "w-a")
    op, _ = a.begin_snapshot_operation(g.runtime_id, g.fencing_token, "checkpoint")
    art = a.issue_artifact(op)
    for call in (lambda: b.issue_artifact(op), lambda: b.resolve_operation(op), lambda: b.commit(op),
                 lambda: b.presign(art["object_key"])):
        with pytest.raises(core.CoordinatorError) as e:
            call()
        assert e.value.code in ("operation_not_found", "runtime_not_found", "object_forbidden")
    with world["tx"]() as c:  # nothing changed for the owner
        assert c.execute("SELECT state FROM runtime WHERE id = %s", (g.runtime_id,)).fetchone()["state"] == "running"


# --- data keys, signed URLs, the full pipeline -----------------------------------------


def test_checkpoint_and_close_over_the_worker_channel_without_the_master_key(world, tmp_path):
    a = online(world)
    pid = ready_profile(world)
    g = running(world, pid)
    op1, base = a.begin_snapshot_operation(g.runtime_id, g.fencing_token, "checkpoint")
    overlay = b'{"format": "storage-state/v1", "state": {"cookies": [], "origins": []}}'
    assert export_via_worker(world, a, g, op1, overlay, OVERLAY, tmp_path, base_full_rev=base) == core.CommitResult(1, False)
    op2, _ = a.begin_snapshot_operation(g.runtime_id, g.fencing_token, "close")
    full = b"tar of the profile" * 100
    assert export_via_worker(world, a, g, op2, full, FULL, tmp_path, receipt=receipt(g)) == core.CommitResult(2, False)
    # The coordinator opens what the worker sealed under the issued key, with its master key.
    with world["tx"]() as c:
        snap = c.execute("SELECT s.* FROM session_revision r JOIN session_snapshot s ON s.snapshot_id = r.snapshot_id "
                         "WHERE r.profile_id = %s AND r.rev = 2", (pid,)).fetchone()
        art = c.execute("SELECT * FROM operation_artifact WHERE operation_id = %s", (op2,)).fetchone()
    assert snap["snapshot_id"] == art["snapshot_id"] and snap["object_key"] == art["object_key"]
    assert open_snapshot(world["key"], world["ws"], pid, snap["snapshot_id"], snap["envelope"],
                         world["store"].get(snap["object_key"])) == full
    # A retry of a finished operation lands on the same revision, no new artifact.
    assert export_via_worker(world, a, g, op2, full, FULL, tmp_path, receipt=receipt(g)) == core.CommitResult(2, True)


def test_the_artifact_is_issued_once_and_is_immutable(world):
    a = online(world)
    g = running(world, ready_profile(world))
    op, _ = a.begin_snapshot_operation(g.runtime_id, g.fencing_token, "checkpoint")
    first, again = a.issue_artifact(op), a.issue_artifact(op)
    assert first["snapshot_id"] == again["snapshot_id"] and first["dek"] == again["dek"] and len(first["dek"]) == 32
    with world["tx"]() as c, pytest.raises(psycopg.errors.CheckViolation):
        c.execute("UPDATE operation_artifact SET object_key = 'x' WHERE operation_id = %s", (op,))


@pytest.mark.parametrize("tamper", ["no_artifact", "other_snapshot_id", "own_key", "other_object_key"])
def test_a_snapshot_must_be_the_issued_artifact(world, tamper):
    a = online(world)
    g = running(world, ready_profile(world))
    op, base = a.begin_snapshot_operation(g.runtime_id, g.fencing_token, "checkpoint")
    fields = dict(fmt=OVERLAY, engine="camoufox", engine_build_id=BUILD, ciphertext_sha256="a" * 64, size=10,
                  status="quarantined", receipt=None, base_full_rev=base)
    if tamper == "no_artifact":
        env, sid, key = {"envelope_version": 1, "nonce": "00"}, uuid.uuid4(), None
    else:
        art = a.issue_artifact(op)
        env, sid, key = {**art["envelope"], "nonce": "00" * 12}, art["snapshot_id"], None
        if tamper == "other_snapshot_id":
            sid = uuid.uuid4()
        elif tamper == "own_key":
            env = {**env, "wrapped_dek": "ab" * 48}
        else:
            key = "ws/other/key.enc"
    with pytest.raises(core.CoordinatorError) as e:
        a.register_snapshot(op, sid, object_key=key, envelope=env, **fields)
    assert e.value.code == ("artifact_required" if tamper == "no_artifact" else "artifact_mismatch")


def test_signed_urls_create_once_never_overwrite_and_never_delete(world):
    a = online(world)
    g = running(world, ready_profile(world))
    op, _ = a.begin_snapshot_operation(g.runtime_id, g.fencing_token, "checkpoint")
    art = a.issue_artifact(op)
    urls = a.presign(art["object_key"])
    assert set(urls) == {"head", "put", "get"}
    raw = httpx.Client(timeout=30)
    # Without the signed If-None-Match header the PUT is not accepted.
    assert raw.put(urls["put"]["url"], content=b"x", headers={"Content-Type": "application/octet-stream"}).status_code in (400, 403)
    st = PresignedStore(a.presign)
    assert st.put_verified(art["object_key"], b"first") == hashlib.sha256(b"first").hexdigest()
    with pytest.raises(StoreError, match="different content"):
        st.put_verified(art["object_key"], b"second")
    assert raw.request("PUT", urls["put"]["url"], content=b"second", headers=urls["put"]["headers"]).status_code in (409, 412)
    assert raw.delete(urls["get"]["url"]).status_code in (400, 403, 405)
    assert world["store"].get(art["object_key"]) == b"first"


# --- restore ---------------------------------------------------------------------------------


def test_restore_material_opens_the_head_with_issued_keys_only(world, tmp_path):
    a = online(world)
    pid = ready_profile(world)
    g = running(world, pid)
    op, _ = a.begin_snapshot_operation(g.runtime_id, g.fencing_token, "close")
    full = b"restored profile bytes"
    export_via_worker(world, a, g, op, full, FULL, tmp_path, receipt=receipt(g))
    assert a.confirm_stop(g.runtime_id, _proof(a, g)) in ("ready", "recovery_required")
    g2 = running(world, pid)
    material = a.restore_material(g2.runtime_id)
    plan = plan_from_material(material)
    assert plan.head_rev == 1 and plan.overlay is None
    st = PresignedStore(a.presign)

    def fetch(snap):
        return open_with_key(st.get(snap["object_key"]), snap, dek=material["keys"][str(snap["snapshot_id"])],
                             workspace_id=material["workspace_id"], profile_id=pid, identity_version=1)

    seen = {}
    out = staged_restore(plan, fetch=fetch, prepare_empty=lambda: None,
                         unpack=lambda data: seen.setdefault("data", data) and {"build": BUILD, "clean_close": receipt(g)},
                         discard=lambda: None)
    assert seen["data"] == full and out["full_rev"] == 1
    assert "master" not in str(material).lower()  # what crosses the channel: plan + per-snapshot keys


def test_no_restore_material_without_the_lease(world, tmp_path):
    a = online(world)
    pid = ready_profile(world)
    g = running(world, pid)
    a.revoke_start(g.runtime_id)
    a.confirm_stop(g.runtime_id, _proof(a, g))
    with pytest.raises(core.CoordinatorError) as e:
        a.restore_material(g.runtime_id)
    assert e.value.code == "no_lease"


def _proof(a, g) -> dict:
    a.revoke_start(g.runtime_id)
    return {"kind": "same_boot", "worker_id": "w-a", "worker_boot_id": g.worker_boot_id, "agent_instance": "agent-1",
            "start_revoked": True, "container_running": False, "container_state": "absent",
            "observed_running": True, "journal_entry": True, "never_created": False, "never_started": False}


# --- commands --------------------------------------------------------------------------------


def test_commands_reach_only_their_worker_and_are_acknowledged(world):
    a, b = online(world, "w-a"), online(world, "w-b")
    with world["tx"]() as c:
        cid = c.execute("INSERT INTO worker_command (worker_id, kind, payload) VALUES ('w-a', 'checkpoint', %s) "
                        "RETURNING id", (Jsonb({"n": 1}),)).fetchone()["id"]
    assert b.poll(0) == []
    got = a.poll(0)
    assert [x["id"] for x in got] == [str(cid)] and got[0]["payload"] == {"n": 1}
    with pytest.raises(core.CoordinatorError) as e:
        b.ack(cid, {"ok": True})
    assert e.value.code == "command_not_found"
    a.ack(cid, {"ok": True})
    assert a.poll(0) == []


def test_long_poll_returns_when_a_command_arrives(world):
    a = online(world)
    import threading

    def later():
        time.sleep(1.0)
        with world["tx"]() as c:
            c.execute("INSERT INTO worker_command (worker_id, kind) VALUES ('w-a', 'checkpoint')")

    threading.Thread(target=later, daemon=True).start()
    t0 = time.monotonic()
    got = a.poll(10)
    took = time.monotonic() - t0
    assert got and 0.8 < took < 5
    for x in got:
        a.ack(x["id"], {})


def test_an_unreachable_coordinator_is_unavailable_not_a_refusal():
    c = HttpCoordinator("http://127.0.0.1:9", "phw_x", timeout_s=1)
    with pytest.raises(CoordinatorUnavailable):
        c.renew(uuid.uuid4(), 1, "boot", 1)


# --- regressions from the M2 code review --------------------------------------------------------


def test_f6_a_worker_cannot_submit_an_admins_power_off_proof(world):
    a = online(world)
    g = running(world, ready_profile(world))
    with pytest.raises(core.CoordinatorError) as e:
        a.confirm_stop(g.runtime_id, {"kind": "power_off", "worker_id": "w-a", "admin_id": "x", "provider_record": "y"})
    assert e.value.code == "bad_evidence"
    with world["tx"]() as c:
        assert c.execute("SELECT stop_confirmed_at FROM runtime WHERE id = %s", (g.runtime_id,)).fetchone()["stop_confirmed_at"] is None


def test_f5_the_answer_comes_only_after_the_commit(database, store, tmp_path, monkeypatch):
    """Review finding 5: the transaction used to COMMIT after the response was sent."""
    import profilehub.db as phdb

    key_file = tmp_path / "master.key"
    key_file.write_text(base64.b64encode(database["key"]).decode())
    key_file.chmod(0o600)
    app = create_worker_app(Settings(database_url=database["url"], master_key_file=key_file, environment="test"),
                            store=store, scheduler=False)
    events: list[str] = []

    @app.middleware("http")
    async def mark(request, call_next):
        response = await call_next(request)
        events.append("response")
        return response

    real_tx = phdb.tx

    @contextlib.contextmanager
    def recording_tx():
        with real_tx() as c:
            yield c
        events.append("commit")

    with TestClient(app, base_url="http://worker-api") as http:
        monkeypatch.setattr(phdb, "tx", recording_tx)
        with psycopg.connect(database["url"], row_factory=dict_row) as conn, conn.transaction():
            token = worker_ops.create_credential(conn, "w-f5")
        events.clear()
        r = http.post("/worker/v1/register", headers={"Authorization": f"Bearer {token}"},
                      json={"worker_id": "w-f5", "worker_class": "dev", "arch": "arm64", "boot_id": "b"})
        assert r.status_code == 200
    # auth commit, the handler's commit, THEN the response
    assert events[-1] == "response" and events.count("commit") >= 2 and events.index("response") > 1
