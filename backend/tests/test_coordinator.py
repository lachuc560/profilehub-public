"""S1.3 (session/commit) and the DB half of S1.6 (lease/fencing rules).

Real Postgres + a real S3 API (SeaweedFS in DEV, R2 in production). Faults are
injected at every boundary of the snapshot pipeline (CLOUD_SYNC_DESIGN §5.4)
and every renewal rule of §5.6 is checked on the database side.
"""

from __future__ import annotations

import contextlib
import hashlib
import os
import secrets
import threading
import uuid
from pathlib import Path

import psycopg
import pytest
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from profilehub.coordinator import core, pipeline
from profilehub.coordinator.core import CoordinatorError
from profilehub.coordinator.store import ObjectStore, Quarantine, QuarantineCorrupt, StoreError

pytestmark = pytest.mark.db

BUILD = "camoufox@156.0.1-beta.36+a1"
WORKER = "w-dev-1"
FULL, OVERLAY, INITIAL = "camoufox-profile/v1", "storage-state/v1", "initial-empty/v1"
IDENTITY_CHECKSUM = "c" * 64


def _env(name: str) -> str | None:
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
                    f"ph-test-{secrets.token_hex(4)}")
    try:
        s.ensure_bucket()
    except Exception as e:  # noqa: BLE001
        pytest.skip(f"S3 endpoint unreachable: {type(e).__name__}")
    return s


@pytest.fixture(scope="module")
def db(database):
    url = database["url"]

    @contextlib.contextmanager
    def tx():
        with psycopg.connect(url, row_factory=dict_row) as conn, conn.transaction():
            yield conn

    with tx() as c:
        core.register_worker(c, WORKER, "dev-arm64", "arm64", "boot-A")
        core.mark_reconciled(c, WORKER, "boot-A")
    return {"tx": tx, "ws": database["workspace_id"], "key": secrets.token_bytes(32)}


def new_profile(db, with_identity: bool = True) -> uuid.UUID:
    with db["tx"]() as c:
        pid = c.execute(
            """INSERT INTO browser_profile (workspace_id, name, engine, engine_build_id, target_os, identity_request,
                   lifecycle_state, pending_operation, current_identity_version)
               VALUES (%s, %s, 'camoufox', %s, 'windows', %s, 'maintenance', 'initial', %s) RETURNING id""",
            (db["ws"], f"co-{uuid.uuid4().hex[:8]}", BUILD, Jsonb({}), 1 if with_identity else None)).fetchone()["id"]
        if with_identity:
            c.execute(
                """INSERT INTO identity_version (profile_id, version, engine, engine_build_id, config_schema_version,
                       target_os, locale, timezone, payload, checksum, identity_hash, reason)
                   VALUES (%s, 1, 'camoufox', %s, 1, 'windows', 'en-US', 'UTC', %s, %s, %s, 'create')""",
                (pid, BUILD, Jsonb({}), IDENTITY_CHECKSUM, f"test-{pid}"))
    return pid


def op_kind(db, op_id) -> str:
    with db["tx"]() as c:
        return c.execute("SELECT kind FROM checkpoint_operation WHERE operation_id = %s", (op_id,)).fetchone()["kind"]


def export(db, store, q, profile_id, op_id, data=b"profile-archive", faults=None, receipt=None, fmt=None, base=None,
           identity_version=1):
    """initial -> typed empty r0; close with a receipt -> full; anything else -> overlay on r0 unless told."""
    if fmt is None:
        kind = op_kind(db, op_id)
        fmt = INITIAL if kind == "initial" else (FULL if receipt is not None else OVERLAY)
        if fmt == OVERLAY and base is None:
            base = 0
    return pipeline.export_and_commit(
        db["tx"], store, q, master_key=db["key"], workspace_id=db["ws"], profile_id=profile_id, operation_id=op_id,
        plaintext=data, fmt=fmt, engine="camoufox", engine_build_id=BUILD, identity_version=identity_version,
        faults=faults, receipt=receipt, base_full_rev=base)


def receipt(g, **over) -> dict:
    """The runner's clean-close receipt for runtime `g` (runtime/runner.py)."""
    return {"receipt_version": 1, "clean": True, "runtime_id": str(g.runtime_id), "profile_id": str(g.profile_id),
            "fencing_token": g.fencing_token, "boot_id": g.worker_boot_id, "engine": "camoufox", "build": BUILD,
            "identity_checksum": IDENTITY_CHECKSUM, "reason": "requested", **over}


def data_state(db, runtime_id) -> str:
    with db["tx"]() as c:
        return c.execute("SELECT data_state FROM runtime WHERE id = %s", (runtime_id,)).fetchone()["data_state"]


def state(db, profile_id) -> dict:
    with db["tx"]() as c:
        return c.execute("SELECT lifecycle_state, head_session_rev, pending_operation, engine_locked_at "
                         "FROM browser_profile WHERE id = %s", (profile_id,)).fetchone()


def revisions(db, profile_id) -> list[tuple[int, str]]:
    with db["tx"]() as c:
        return [(r["rev"], r["kind"]) for r in c.execute(
            "SELECT rev, kind FROM session_revision WHERE profile_id = %s ORDER BY rev", (profile_id,)).fetchall()]


def ready_profile(db, store, tmp_path) -> uuid.UUID:
    pid = new_profile(db)
    with db["tx"]() as c:
        op, _ = core.begin_maintenance(c, pid, "initial")
    export(db, store, Quarantine(tmp_path / "q-init"), pid, op, data=b"")
    return pid


def start_runtime(db, pid):
    with db["tx"]() as c:
        g = core.acquire_runtime(c, pid, WORKER)
    with db["tx"]() as c:
        assert core.renew(c, g.runtime_id, g.fencing_token, g.worker_boot_id, 1).accepted
    with db["tx"]() as c:
        core.activate(c, g.runtime_id, g.fencing_token)
    return g


def stop_runtime(db, g, running=False, never_created=False, **extra):
    with db["tx"]() as c:
        core.revoke_start(c, g.runtime_id)
    evidence = {"kind": "same_boot", "worker_boot_id": g.worker_boot_id, "start_revoked": True,
                "container_running": running, "container_state": "absent", "never_created": never_created,
                "journal_entry": never_created, "observed_running": False, **extra}
    with db["tx"]() as c:
        return core.confirm_stop(c, g.runtime_id, evidence)


# --- S1.3 -------------------------------------------------------------------------


def test_new_profile_is_ready_only_after_r0(db, store, tmp_path):
    pid = new_profile(db)
    with db["tx"]() as c:
        op, _ = core.begin_maintenance(c, pid, "initial")
    assert state(db, pid)["lifecycle_state"] == "maintenance"
    # The maintenance lease never grants a launch.
    with db["tx"]() as c, pytest.raises(CoordinatorError) as e:
        core.acquire_runtime(c, pid, WORKER)
    assert e.value.code == "lease_held"
    r = export(db, store, Quarantine(tmp_path), pid, op, data=b"")
    assert r == core.CommitResult(0, False)
    s = state(db, pid)
    assert s["lifecycle_state"] == "ready" and s["head_session_rev"] == 0 and s["engine_locked_at"] is not None
    assert Quarantine(tmp_path).list() == []


def test_checkpoint_close_and_idempotent_retry(db, store, tmp_path):
    pid = ready_profile(db, store, tmp_path)
    g = start_runtime(db, pid)
    assert state(db, pid)["lifecycle_state"] == "running"
    q = Quarantine(tmp_path / "q")
    with db["tx"]() as c:
        op1, base = core.begin_snapshot_operation(c, g.runtime_id, g.fencing_token, "checkpoint")
    assert base == 0
    assert export(db, store, q, pid, op1) == core.CommitResult(1, False)
    # Retrying the same operation (lost ACK) returns the same revision, nothing new.
    with db["tx"]() as c:
        assert core.commit(c, op1) == core.CommitResult(1, True)
    with db["tx"]() as c:
        op2, base = core.begin_snapshot_operation(c, g.runtime_id, g.fencing_token, "close")
    assert base == 1 and state(db, pid)["lifecycle_state"] == "closing"
    assert export(db, store, q, pid, op2, receipt=receipt(g)).rev == 2
    assert data_state(db, g.runtime_id) == "final_committed"
    assert stop_runtime(db, g) == "ready"
    assert revisions(db, pid) == [(0, "initial"), (1, "checkpoint"), (2, "close")]


def test_one_pipeline_per_profile(db, store, tmp_path):
    pid = ready_profile(db, store, tmp_path)
    g = start_runtime(db, pid)
    with db["tx"]() as c:
        core.begin_snapshot_operation(c, g.runtime_id, g.fencing_token, "checkpoint")
    with db["tx"]() as c, pytest.raises(CoordinatorError) as e:
        core.begin_snapshot_operation(c, g.runtime_id, g.fencing_token, "checkpoint")
    assert e.value.code == "pipeline_busy"


def test_lost_ack_of_close_then_agent_restart_resolves_to_same_revision(db, store, tmp_path):
    pid = ready_profile(db, store, tmp_path)
    g = start_runtime(db, pid)
    q = Quarantine(tmp_path / "q")
    with db["tx"]() as c:
        op, _ = core.begin_snapshot_operation(c, g.runtime_id, g.fencing_token, "close")
    with pytest.raises(pipeline.Fault):
        export(db, store, q, pid, op, faults={"after_commit_before_ack"}, receipt=receipt(g))
    # The commit happened; the agent never heard it and restarts with its quarantine.
    [manifest] = q.list()
    with db["tx"]() as c:
        resolved = core.resolve_operation(c, uuid.UUID(manifest["operation_id"]))
    assert {k: resolved[k] for k in ("state", "rev", "kind")} == {"state": "committed", "rev": 1, "kind": "close"}
    stop_runtime(db, g)
    # A recovery attempt for an already committed operation is refused, never redone.
    with db["tx"]() as c, pytest.raises(CoordinatorError) as e:
        core.begin_maintenance(c, pid, "recovery", source_operation_id=op)
    assert e.value.code == "source_not_pending"
    # Re-running the finish step is also safe: write-once upload, idempotent commit.
    with db["tx"]() as c:
        assert core.commit(c, op) == core.CommitResult(1, True)
    q.remove(manifest)
    assert revisions(db, pid) == [(0, "initial"), (1, "close")]
    assert state(db, pid)["lifecycle_state"] == "ready"


def test_upload_failure_goes_through_recovery_with_the_same_operation(db, store, tmp_path):
    pid = ready_profile(db, store, tmp_path)
    g = start_runtime(db, pid)
    q = Quarantine(tmp_path / "q")
    with db["tx"]() as c:
        op, _ = core.begin_snapshot_operation(c, g.runtime_id, g.fencing_token, "close")
    with pytest.raises(pipeline.Fault):
        export(db, store, q, pid, op, faults={"before_upload"}, receipt=receipt(g))
    # The browser is stopped anyway; data stays in quarantine.
    assert stop_runtime(db, g) == "recovery_required"
    [manifest] = q.list()
    with db["tx"]() as c:
        attempt, _ = core.begin_maintenance(c, pid, "recovery", source_operation_id=op)
    assert state(db, pid)["lifecycle_state"] == "maintenance"
    r = pipeline.finish(db["tx"], store, q, manifest, workspace_id=db["ws"], commit_operation_id=attempt)
    assert r == core.CommitResult(1, False)
    with db["tx"]() as c:
        row = c.execute("SELECT operation_id FROM session_revision WHERE profile_id = %s AND rev = 1",
                        (pid,)).fetchone()
        attempt_row = c.execute("SELECT state, source_operation_id FROM checkpoint_operation WHERE operation_id = %s",
                                (attempt,)).fetchone()
    assert row["operation_id"] == op  # the revision belongs to the ORIGINAL data operation
    assert attempt_row == {"state": "committed", "source_operation_id": op}
    assert state(db, pid)["lifecycle_state"] == "ready" and q.list() == []


def test_crash_inside_commit_rolls_back_and_retry_commits_once(db, store, tmp_path):
    pid = ready_profile(db, store, tmp_path)
    g = start_runtime(db, pid)
    q = Quarantine(tmp_path / "q")
    with db["tx"]() as c:
        op, _ = core.begin_snapshot_operation(c, g.runtime_id, g.fencing_token, "checkpoint")
    with pytest.raises(pipeline.Fault):
        export(db, store, q, pid, op, faults={"commit_ack_lost"})
    assert revisions(db, pid) == [(0, "initial")]
    [manifest] = q.list()
    assert pipeline.finish(db["tx"], store, q, manifest, workspace_id=db["ws"]) == core.CommitResult(1, False)
    assert revisions(db, pid) == [(0, "initial"), (1, "checkpoint")]


def test_corrupt_upload_is_never_committed(db, store, tmp_path, monkeypatch):
    pid = ready_profile(db, store, tmp_path)
    g = start_runtime(db, pid)
    q = Quarantine(tmp_path / "q")
    with db["tx"]() as c:
        op, _ = core.begin_snapshot_operation(c, g.runtime_id, g.fencing_token, "checkpoint")
    real_get = store.get
    monkeypatch.setattr(store, "get", lambda key: real_get(key)[:-1] + b"\x00")
    with pytest.raises(StoreError):
        export(db, store, q, pid, op)
    monkeypatch.setattr(store, "get", real_get)
    with db["tx"]() as c, pytest.raises(CoordinatorError) as e:
        core.commit(c, op)
    assert e.value.code == "snapshot_not_uploaded"
    assert revisions(db, pid) == [(0, "initial")]


def test_stale_base_becomes_orphan_and_conflict(db, store, tmp_path):
    pid = ready_profile(db, store, tmp_path)
    g = start_runtime(db, pid)
    q = Quarantine(tmp_path / "q")
    with db["tx"]() as c:
        op_a, _ = core.begin_snapshot_operation(c, g.runtime_id, g.fencing_token, "checkpoint")
        # A second operation captured at the same base (bypassing the pipeline guard).
        op_b = uuid.uuid4()
        c.execute("""INSERT INTO checkpoint_operation (operation_id, profile_id, kind, runtime_id, worker_boot_id,
                         fencing_token, expected_base_rev) VALUES (%s, %s, 'checkpoint', %s, %s, %s, 0)""",
                  (op_b, pid, g.runtime_id, g.worker_boot_id, g.fencing_token))
    assert export(db, store, q, pid, op_b).rev == 1
    with pytest.raises(CoordinatorError) as e:
        export(db, store, q, pid, op_a)
    assert e.value.code == "base_mismatch"
    with db["tx"]() as c:
        snap = c.execute("SELECT status FROM session_snapshot WHERE operation_id = %s", (op_a,)).fetchone()
    # Not rebased onto the new head, not given a revision: an orphan for the admin.
    assert revisions(db, pid) == [(0, "initial"), (1, "checkpoint")]
    assert state(db, pid)["lifecycle_state"] == "conflict"
    assert snap["status"] == "orphan"
    assert len(q.list()) == 1  # the orphan stays in quarantine for the admin


def test_failed_checkpoints_then_reboot_never_become_ready(db, store, tmp_path):
    pid = ready_profile(db, store, tmp_path)
    worker = f"w-reboot-{uuid.uuid4().hex[:6]}"
    with db["tx"]() as c:
        core.register_worker(c, worker, "dev", "arm64", "boot-1")
        core.mark_reconciled(c, worker, "boot-1")
        g = core.acquire_runtime(c, pid, worker)
    with db["tx"]() as c:
        core.renew(c, g.runtime_id, g.fencing_token, "boot-1", 1)
        core.activate(c, g.runtime_id, g.fencing_token)
    with db["tx"]() as c:
        op, _ = core.begin_snapshot_operation(c, g.runtime_id, g.fencing_token, "checkpoint")
    with pytest.raises(pipeline.Fault):
        export(db, store, Quarantine(tmp_path / "lost"), pid, op, faults={"before_upload"})
    # The host reboots: renewals stop, the lease runs out.
    with db["tx"]() as c:
        c.execute("UPDATE profile_lease SET expires_at = now() - interval '1 second' WHERE profile_id = %s", (pid,))
        assert pid in core.expire_leases(c)
    assert state(db, pid)["lifecycle_state"] == "recovery_required"
    with db["tx"]() as c:
        core.register_worker(c, worker, "dev", "arm64", "boot-2")
    with db["tx"]() as c, pytest.raises(CoordinatorError):  # not reconciled yet
        core.confirm_stop(c, g.runtime_id, {"kind": "new_boot", "worker_boot_id": "boot-2", "container_running": False})
    with db["tx"]() as c:
        core.mark_reconciled(c, worker, "boot-2")
    with db["tx"]() as c:
        new_state = core.confirm_stop(c, g.runtime_id, {"kind": "new_boot", "worker_boot_id": "boot-2",
                                                         "container_running": False})
    # The browser is proven dead, but the last checkpoint never landed: no Ready.
    assert new_state == "recovery_required"
    with db["tx"]() as c:
        assert core.accept_head(c, pid, uuid.uuid4(), "quarantine lost with the host") == "ready"
    assert state(db, pid)["head_session_rev"] == 0


# --- S1.6 (database side) ------------------------------------------------------------


def test_renewal_rules(db, store, tmp_path):
    pid = ready_profile(db, store, tmp_path)
    with db["tx"]() as c:
        g = core.acquire_runtime(c, pid, WORKER)
    rt, tok, boot = g.runtime_id, g.fencing_token, g.worker_boot_id
    with db["tx"]() as c:
        assert core.renew(c, rt, tok + 1, boot, 1).reason == "stale_token"
        assert core.renew(c, rt, tok, "other-boot", 1).reason == "stale_token"
        assert core.renew(c, rt, tok, boot, 0).reason == "bad_sequence"
        assert core.renew(c, rt, tok, boot, 1).accepted
        assert core.renew(c, rt, tok, boot, 1).reason == "bad_sequence"  # replayed request
        assert core.renew(c, rt, tok, boot, 3).accepted  # request 2 was lost: a gap is fine
        assert core.renew(c, rt, tok, boot, 2).reason == "bad_sequence"  # late, reordered request
    with db["tx"]() as c:
        c.execute("UPDATE profile_lease SET expires_at = now() - interval '1 second' WHERE profile_id = %s", (pid,))
    with db["tx"]() as c:
        assert core.renew(c, rt, tok, boot, 4).reason == "expired"  # never revived
        core.expire_leases(c)
    with db["tx"]() as c:
        assert core.renew(c, rt, tok, boot, 5).reason == "lease_expired"
    # No "expired + 15 s" shortcut: a new runtime needs a stop proof first.
    with db["tx"]() as c, pytest.raises(CoordinatorError) as e:
        core.acquire_runtime(c, pid, WORKER)
    assert e.value.code == "lease_held"
    assert state(db, pid)["lifecycle_state"] == "recovery_required"


def test_start_arriving_after_stop_proof_is_refused(db, store, tmp_path):
    pid = ready_profile(db, store, tmp_path)
    with db["tx"]() as c:
        g = core.acquire_runtime(c, pid, WORKER)
    # The stop wins the race: revoke, then prove the container never existed.
    assert stop_runtime(db, g, never_created=True) == "ready"
    # The queued start finally executes and asks for its first grant: refused.
    with db["tx"]() as c:
        ack = core.renew(c, g.runtime_id, g.fencing_token, g.worker_boot_id, 1)
    assert not ack.accepted and ack.reason == "no_lease"


def test_stop_proof_rules(db, store, tmp_path):
    pid = ready_profile(db, store, tmp_path)
    g = start_runtime(db, pid)
    base = {"kind": "same_boot", "worker_boot_id": g.worker_boot_id, "start_revoked": True, "container_running": False}
    with db["tx"]() as c, pytest.raises(CoordinatorError, match="start not revoked"):
        core.confirm_stop(c, g.runtime_id, base)
    with db["tx"]() as c:
        core.revoke_start(c, g.runtime_id)
    for bad, msg in (({"container_running": True}, "still running"), ({"container_running": None}, "unknown"),
                     ({"container_state": "unknown"}, "container is unknown"),
                     ({"worker_boot_id": "boot-Z"}, "boot id differs"), ({"start_revoked": False}, "revoked")):
        with db["tx"]() as c, pytest.raises(CoordinatorError, match=msg):
            core.confirm_stop(c, g.runtime_id, {**base, **bad})
    with db["tx"]() as c, pytest.raises(CoordinatorError, match="admin"):
        core.confirm_stop(c, g.runtime_id, {"kind": "power_off"})
    with db["tx"]() as c:
        # REVIEW_V4_FOLLOWUP: the browser ran and never committed a final full, so the
        # proof unlocks the lease but the session is unresolved: recovery, not Ready.
        assert core.confirm_stop(c, g.runtime_id, {"kind": "power_off", "admin_id": "a", "provider_record": "ticket"}) == "recovery_required"
    assert data_state(db, g.runtime_id) == "dirty"


def test_unreconciled_worker_gets_no_start(db, store, tmp_path):
    pid = ready_profile(db, store, tmp_path)
    with db["tx"]() as c:
        core.register_worker(c, "w-new", "dev", "arm64", "boot-new")
    with db["tx"]() as c, pytest.raises(CoordinatorError) as e:
        core.acquire_runtime(c, pid, "w-new")
    assert e.value.code == "worker_not_reconciled"


def test_one_unconfirmed_runtime_per_profile_is_a_db_invariant(db, store, tmp_path):
    pid = ready_profile(db, store, tmp_path)
    g = start_runtime(db, pid)
    with db["tx"]() as c, pytest.raises(psycopg.errors.UniqueViolation):
        c.execute("INSERT INTO runtime (id, profile_id, worker_id, worker_boot_id, fencing_token, state) "
                  "VALUES (%s, %s, %s, 'boot-A', %s, 'starting')", (uuid.uuid4(), pid, WORKER, g.fencing_token + 1))



def test_a_fenced_runtime_is_never_activated(db, store, tmp_path):
    """A launch that failed (e.g. its proxy preflight) is fenced by the agent;
    a late activate must not turn it into a running session (REVIEW_V6 §5)."""
    pid = ready_profile(db, store, tmp_path)
    g = _granted(db, pid)
    with db["tx"]() as c:
        core.mark_fenced(c, g.runtime_id, "start_failed")
    with db["tx"]() as c, pytest.raises(CoordinatorError) as e:
        core.activate(c, g.runtime_id, g.fencing_token)
    assert e.value.code == "cannot_activate"
    assert stop_runtime(db, g) == "recovery_required"  # granted, so it may have run: not never_started

# --- REVIEW_V4_FOLLOWUP: data resolution ------------------------------------------------


def test_crash_before_first_checkpoint_is_not_ready(db, store, tmp_path):
    pid = ready_profile(db, store, tmp_path)
    g = start_runtime(db, pid)
    # The browser ran (activated), changed things, then crashed with nothing pending.
    assert stop_runtime(db, g) == "recovery_required"
    assert data_state(db, g.runtime_id) == "dirty"
    with db["tx"]() as c, pytest.raises(CoordinatorError):
        core.acquire_runtime(c, pid, WORKER)
    with db["tx"]() as c:
        assert core.accept_head(c, pid, uuid.uuid4(), "lost changes after r0") == "ready"
    assert data_state(db, g.runtime_id) == "accepted_loss" and state(db, pid)["head_session_rev"] == 0


def test_changes_after_a_committed_checkpoint_then_crash_are_not_ready(db, store, tmp_path):
    pid = ready_profile(db, store, tmp_path)
    g = start_runtime(db, pid)
    with db["tx"]() as c:
        op, _ = core.begin_snapshot_operation(c, g.runtime_id, g.fencing_token, "checkpoint")
    assert export(db, store, Quarantine(tmp_path / "q"), pid, op).rev == 1
    # More changes, then a crash while no operation is pending.
    assert stop_runtime(db, g) == "recovery_required"
    with db["tx"]() as c:
        assert core.accept_head(c, pid, uuid.uuid4(), "keep r1") == "ready"
    assert state(db, pid)["head_session_rev"] == 1


def test_close_without_receipt_is_not_a_final_full(db, store, tmp_path):
    pid = ready_profile(db, store, tmp_path)
    g = start_runtime(db, pid)
    with db["tx"]() as c:
        op, _ = core.begin_snapshot_operation(c, g.runtime_id, g.fencing_token, "close")
    assert export(db, store, Quarantine(tmp_path / "q"), pid, op).rev == 1  # an overlay at close (no receipt)
    assert data_state(db, g.runtime_id) == "dirty"
    assert stop_runtime(db, g) == "recovery_required"


def test_receipt_must_belong_to_this_runtime_generation_and_build(db, store, tmp_path):
    pid = ready_profile(db, store, tmp_path)
    g = start_runtime(db, pid)
    with db["tx"]() as c:
        op, _ = core.begin_snapshot_operation(c, g.runtime_id, g.fencing_token, "close")
    for bad in ({"runtime_id": str(uuid.uuid4())}, {"fencing_token": g.fencing_token + 1}, {"build": "camoufox@old"},
                {"clean": False}, {"profile_id": str(uuid.uuid4())}):
        with pytest.raises(CoordinatorError) as e:
            export(db, store, Quarantine(tmp_path / f"q-{secrets.token_hex(3)}"), pid, op, receipt=receipt(g, **bad))
        assert e.value.code == "receipt_mismatch"
    assert revisions(db, pid) == [(0, "initial")]


def test_after_the_final_commit_no_more_snapshots(db, store, tmp_path):
    pid = ready_profile(db, store, tmp_path)
    g = start_runtime(db, pid)
    with db["tx"]() as c:
        op, _ = core.begin_snapshot_operation(c, g.runtime_id, g.fencing_token, "close")
    export(db, store, Quarantine(tmp_path / "q"), pid, op, receipt=receipt(g))
    with db["tx"]() as c, pytest.raises(CoordinatorError) as e:
        core.begin_snapshot_operation(c, g.runtime_id, g.fencing_token, "close")
    assert e.value.code == "runtime_finalized"


def test_never_started_needs_the_evidence_and_no_activation(db, store, tmp_path):
    pid = ready_profile(db, store, tmp_path)
    with db["tx"]() as c:
        g = core.acquire_runtime(c, pid, WORKER)
    with db["tx"]() as c:
        assert core.renew(c, g.runtime_id, g.fencing_token, g.worker_boot_id, 1).accepted  # a grant was given
    # No never_created claim: the agent cannot rule out that a container ran.
    assert stop_runtime(db, g) == "recovery_required"
    with db["tx"]() as c:
        core.accept_head(c, pid, uuid.uuid4(), "unknown start")
    g2 = start_runtime(db, pid)  # activated: a claim of never_created cannot clean it
    assert stop_runtime(db, g2, never_created=True) == "recovery_required"
    assert data_state(db, g2.runtime_id) == "dirty"


def test_accept_head_does_not_clear_a_binding_conflict(db, store, tmp_path):
    pid = ready_profile(db, store, tmp_path)
    g = start_runtime(db, pid)
    stop_runtime(db, g)
    with db["tx"]() as c:
        c.execute("UPDATE browser_profile SET lifecycle_state = 'binding_conflict', state_reason = 'account_taken' "
                  "WHERE id = %s", (pid,))
    with db["tx"]() as c:
        assert core.accept_head(c, pid, uuid.uuid4(), "keep head") == "binding_conflict"
    assert data_state(db, g.runtime_id) == "accepted_loss"


def test_accept_head_settles_a_base_conflict_in_favour_of_the_head(db, store, tmp_path):
    pid = ready_profile(db, store, tmp_path)
    g = start_runtime(db, pid)
    q = Quarantine(tmp_path / "q")
    with db["tx"]() as c:
        op_a, _ = core.begin_snapshot_operation(c, g.runtime_id, g.fencing_token, "checkpoint")
        op_b = uuid.uuid4()
        c.execute("""INSERT INTO checkpoint_operation (operation_id, profile_id, kind, runtime_id, worker_boot_id,
                         fencing_token, expected_base_rev) VALUES (%s, %s, 'checkpoint', %s, %s, %s, 0)""",
                  (op_b, pid, g.runtime_id, g.worker_boot_id, g.fencing_token))
    export(db, store, q, pid, op_b)
    with pytest.raises(CoordinatorError):
        export(db, store, q, pid, op_a)
    stop_runtime(db, g)
    assert state(db, pid)["lifecycle_state"] == "conflict"
    with db["tx"]() as c:
        assert core.accept_head(c, pid, uuid.uuid4(), "orphan not needed") == "ready"


# --- REVIEW_V4_FOLLOWUP: integrity and one artifact per operation ------------------------


def _pending_checkpoint(db, store, tmp_path):
    pid = ready_profile(db, store, tmp_path)
    g = start_runtime(db, pid)
    with db["tx"]() as c:
        op, _ = core.begin_snapshot_operation(c, g.runtime_id, g.fencing_token, "checkpoint")
    return pid, g, op


@pytest.mark.parametrize("damage", ["replace", "truncate"])
def test_damaged_quarantine_is_never_uploaded_or_committed(db, store, tmp_path, damage):
    pid, g, op = _pending_checkpoint(db, store, tmp_path)
    root = tmp_path / "q"
    with pytest.raises(pipeline.Fault):
        export(db, store, Quarantine(root), pid, op, faults={"before_upload"})
    enc = root / str(pid) / f"{op}.enc"
    original = enc.read_bytes()
    enc.write_bytes(b"x" * len(original) if damage == "replace" else original[:-7])
    q = Quarantine(root)  # the agent restarted and scans its quarantine
    [manifest] = q.list()
    with pytest.raises(QuarantineCorrupt):
        pipeline.finish(db["tx"], store, q, manifest, workspace_id=db["ws"])
    with db["tx"]() as c:
        snap = core.bound_snapshot(c, op)
    assert snap["status"] == "quarantined" and snap["object_key"] is None  # never uploaded
    assert not store.exists(f"ws/{db['ws']}/profiles/{pid}/snapshots/{snap['snapshot_id']}.enc")
    assert revisions(db, pid) == [(0, "initial")]
    assert q.list() == [] and len(list((root / "corrupt").iterdir())) == 1  # kept for diagnosis
    assert stop_runtime(db, g) == "recovery_required"


def test_two_exporters_of_one_operation_bind_one_snapshot_and_one_revision(db, store, tmp_path):
    pid, g, op = _pending_checkpoint(db, store, tmp_path)
    results, errors = [], []

    def run():
        try:
            results.append(export(db, store, Quarantine(tmp_path / "q"), pid, op))
        except Exception as e:  # noqa: BLE001
            errors.append(repr(e))

    threads = [threading.Thread(target=run) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(30)
    assert not errors
    assert sorted(r.already_committed for r in results) == [False, True] and {r.rev for r in results} == {1}
    with db["tx"]() as c:
        n = c.execute("SELECT count(*) AS n FROM session_snapshot WHERE operation_id = %s", (op,)).fetchone()["n"]
    assert n == 1 and revisions(db, pid) == [(0, "initial"), (1, "checkpoint")]


@pytest.mark.parametrize("fault", ["after_quarantine", "after_upload", "before_commit", "commit_ack_lost",
                                   "after_commit_before_ack"])
def test_retry_of_the_whole_export_reuses_the_artifact(db, store, tmp_path, fault):
    pid, g, op = _pending_checkpoint(db, store, tmp_path)
    root = tmp_path / "q"
    with pytest.raises(pipeline.Fault):
        export(db, store, Quarantine(root), pid, op, faults={fault})
    [sealed] = Quarantine(root).list() or [None]
    with db["tx"]() as c:
        bound = core.bound_snapshot(c, op)
    first = str(bound["snapshot_id"]) if bound else sealed["snapshot_id"]  # unbound if it crashed before register
    # A fresh process re-runs the entrypoint with the same content.
    r = export(db, store, Quarantine(root), pid, op)
    assert r.rev == 1 and r.already_committed == (fault == "after_commit_before_ack")
    with db["tx"]() as c:
        snaps = c.execute("SELECT snapshot_id FROM session_snapshot WHERE operation_id = %s", (op,)).fetchall()
    assert [str(s["snapshot_id"]) for s in snaps] == [first]
    assert revisions(db, pid) == [(0, "initial"), (1, "checkpoint")] and Quarantine(root).list() == []


def test_different_content_for_the_same_operation_is_refused(db, store, tmp_path):
    pid, g, op = _pending_checkpoint(db, store, tmp_path)
    with pytest.raises(pipeline.Fault):
        export(db, store, Quarantine(tmp_path / "q"), pid, op, faults={"before_upload"})
    with pytest.raises(CoordinatorError) as e:
        export(db, store, Quarantine(tmp_path / "q"), pid, op, data=b"something else")
    assert e.value.code == "artifact_conflict"


def test_a_second_snapshot_cannot_bind_to_an_operation(db, store, tmp_path):
    pid, g, op = _pending_checkpoint(db, store, tmp_path)
    kw = dict(fmt=OVERLAY, engine="camoufox", engine_build_id=BUILD, object_key=None, size=3,
              envelope={"identity_version": 1}, status="quarantined", base_full_rev=0)
    with db["tx"]() as c:
        core.register_snapshot(c, op, uuid.uuid4(), ciphertext_sha256="a" * 64, **kw)
    with db["tx"]() as c, pytest.raises(CoordinatorError) as e:
        core.register_snapshot(c, op, uuid.uuid4(), ciphertext_sha256="b" * 64, **kw)
    assert e.value.code == "snapshot_conflict"


def test_snapshot_and_finished_operation_rows_are_immutable(db, store, tmp_path):
    pid = ready_profile(db, store, tmp_path)
    with db["tx"]() as c:
        snap = c.execute("SELECT snapshot_id, operation_id FROM session_snapshot WHERE profile_id = %s", (pid,)).fetchone()
    with db["tx"]() as c, pytest.raises(psycopg.errors.CheckViolation):
        c.execute("UPDATE session_snapshot SET ciphertext_sha256 = %s WHERE snapshot_id = %s",
                  (hashlib.sha256(b"x").hexdigest(), snap["snapshot_id"]))
    with db["tx"]() as c, pytest.raises(psycopg.errors.CheckViolation):
        c.execute("UPDATE checkpoint_operation SET expected_base_rev = 5 WHERE operation_id = %s",
                  (snap["operation_id"],))


# --- REVIEW_V4_FOLLOWUP: maintenance and time ------------------------------------------


def _expire(db, pid):
    with db["tx"]() as c:
        c.execute("UPDATE profile_lease SET expires_at = now() - interval '1 second' WHERE profile_id = %s", (pid,))
    with db["tx"]() as c:
        assert pid in core.expire_leases(c)


def test_expired_initial_maintenance_continues_only_as_a_fenced_recovery_attempt(db, store, tmp_path):
    pid = new_profile(db)
    with db["tx"]() as c:
        op0, t0 = core.begin_maintenance(c, pid, "initial")
    root = tmp_path / "q"
    with pytest.raises(pipeline.Fault):
        export(db, store, Quarantine(root), pid, op0, data=b"", faults={"before_upload"})
    _expire(db, pid)
    assert state(db, pid)["lifecycle_state"] == "recovery_required"
    with db["tx"]() as c, pytest.raises(CoordinatorError) as e:
        core.begin_maintenance(c, pid, "initial")
    assert e.value.code == "lease_held"
    with db["tx"]() as c:
        a1, t1 = core.begin_maintenance(c, pid, "recovery", source_operation_id=op0)
    assert t1 > t0
    q = Quarantine(root)  # after an agent restart
    [manifest] = q.list()
    with pytest.raises(CoordinatorError) as e:  # the old token cannot commit
        pipeline.finish(db["tx"], store, q, manifest, workspace_id=db["ws"])
    assert e.value.code == "lease_invalid"
    # The recovery attempt itself is interrupted and superseded by a newer one.
    _expire(db, pid)
    with db["tx"]() as c:
        a2, t2 = core.begin_maintenance(c, pid, "recovery", source_operation_id=op0)
    with pytest.raises(CoordinatorError) as e:
        pipeline.finish(db["tx"], store, q, manifest, workspace_id=db["ws"], commit_operation_id=a1)
    assert e.value.code in ("operation_finished", "lease_invalid")
    r = pipeline.finish(db["tx"], store, q, manifest, workspace_id=db["ws"], commit_operation_id=a2)
    assert r == core.CommitResult(0, False)
    s = state(db, pid)
    assert s["lifecycle_state"] == "ready" and s["head_session_rev"] == 0
    with db["tx"]() as c:
        rows = {r["operation_id"]: r["state"] for r in c.execute(
            "SELECT operation_id, state FROM checkpoint_operation WHERE profile_id = %s", (pid,)).fetchall()}
    assert rows == {op0: "committed", a1: "superseded", a2: "committed"}


def test_expiry_tick_rechecks_the_deadline_under_the_lock(db, store, tmp_path, monkeypatch):
    pid = ready_profile(db, store, tmp_path)
    with db["tx"]() as c:
        g = core.acquire_runtime(c, pid, WORKER)
    with db["tx"]() as c:
        c.execute("UPDATE profile_lease SET expires_at = now() - interval '1 second' WHERE profile_id = %s", (pid,))
    real_lock = core._lock

    def lock_after_a_renewal(conn, profile_id):
        # A renewal commits between the tick's scan and its lock.
        with db["tx"]() as other:
            other.execute("UPDATE profile_lease SET expires_at = now() + interval '30 seconds' WHERE profile_id = %s",
                          (profile_id,))
        return real_lock(conn, profile_id)

    monkeypatch.setattr(core, "_lock", lock_after_a_renewal)
    with db["tx"]() as c:
        assert pid not in core.expire_leases(c)
    monkeypatch.setattr(core, "_lock", real_lock)
    with db["tx"]() as c:
        assert core.renew(c, g.runtime_id, g.fencing_token, g.worker_boot_id, 1).accepted


def test_agent_restart_on_the_same_boot_must_reconcile_again(db, store, tmp_path):
    pid = ready_profile(db, store, tmp_path)
    w = f"w-inst-{uuid.uuid4().hex[:6]}"
    with db["tx"]() as c:
        core.register_worker(c, w, "dev", "arm64", "boot-1", agent_instance="agent-a")
        core.mark_reconciled(c, w, "boot-1", "agent-a")
    with db["tx"]() as c:
        core.register_worker(c, w, "dev", "arm64", "boot-1", agent_instance="agent-b")
    with db["tx"]() as c, pytest.raises(CoordinatorError) as e:
        core.acquire_runtime(c, pid, w)
    assert e.value.code == "worker_not_reconciled"


# --- REVIEW_V5 -------------------------------------------------------------------------


def _close_op(db, store, tmp_path):
    pid = ready_profile(db, store, tmp_path)
    g = start_runtime(db, pid)
    with db["tx"]() as c:
        op, _ = core.begin_snapshot_operation(c, g.runtime_id, g.fencing_token, "close")
    return pid, g, op


@pytest.mark.parametrize("case", ["overlay_with_receipt", "full_without_receipt", "initial_at_close",
                                  "overlay_without_base", "unknown_format"])
def test_snapshot_kind_table_refuses_wrong_combinations(db, store, tmp_path, case):
    """V5-03: an overlay can never become a final full, whatever the caller sends."""
    pid, g, op = _close_op(db, store, tmp_path)
    kw = {"overlay_with_receipt": dict(fmt=OVERLAY, base=0, receipt=receipt(g)),
          "full_without_receipt": dict(fmt=FULL),
          "initial_at_close": dict(fmt=INITIAL, data=b""),
          "overlay_without_base": dict(fmt=OVERLAY, base=None),
          "unknown_format": dict(fmt="chromium-user-data/v1", receipt=receipt(g))}[case]
    with pytest.raises(CoordinatorError) as e:
        export(db, store, Quarantine(tmp_path / "q"), pid, op, **kw)
    assert e.value.code in ("bad_snapshot_kind", "bad_lineage")
    assert revisions(db, pid) == [(0, "initial")] and data_state(db, g.runtime_id) == "dirty"


def test_an_overlay_cannot_sit_on_another_overlay(db, store, tmp_path):
    pid = ready_profile(db, store, tmp_path)
    g = start_runtime(db, pid)
    q = Quarantine(tmp_path / "q")
    with db["tx"]() as c:
        op1, _ = core.begin_snapshot_operation(c, g.runtime_id, g.fencing_token, "checkpoint")
    assert export(db, store, q, pid, op1).rev == 1  # overlay r1 on r0
    with db["tx"]() as c:
        op2, _ = core.begin_snapshot_operation(c, g.runtime_id, g.fencing_token, "checkpoint")
    with pytest.raises(CoordinatorError) as e:
        export(db, store, q, pid, op2, fmt=OVERLAY, base=1)  # r1 is an overlay, not a full
    assert e.value.code == "bad_lineage"


def test_commit_revalidates_a_row_that_bypassed_registration(db, store, tmp_path):
    """Astra's V5-03 repro on real Postgres: an overlay row with a receipt on a
    close operation, inserted directly, must not commit or finalize anything."""
    pid, g, op = _close_op(db, store, tmp_path)
    sid = uuid.uuid4()
    with db["tx"]() as c:
        c.execute(
            """INSERT INTO session_snapshot (snapshot_id, operation_id, profile_id, runtime_id, fencing_token,
                   expected_base_rev, kind, format, engine, engine_build_id, object_key, envelope, ciphertext_sha256,
                   size, status, receipt, base_full_rev)
               VALUES (%s, %s, %s, %s, %s, 0, 'close', %s, 'camoufox', %s, 'k', %s, %s, 3, 'uploaded', %s, 0)""",
            (sid, op, pid, g.runtime_id, g.fencing_token, OVERLAY, BUILD, Jsonb({"identity_version": 1}),
             "a" * 64, Jsonb(receipt(g))))
        c.execute("UPDATE checkpoint_operation SET snapshot_id = %s WHERE operation_id = %s", (sid, op))
    with db["tx"]() as c, pytest.raises(CoordinatorError) as e:
        core.commit(c, op)
    assert e.value.code == "bad_snapshot_kind"
    assert revisions(db, pid) == [(0, "initial")] and data_state(db, g.runtime_id) == "dirty"


@pytest.mark.parametrize("bad", [{"boot_id": "boot-other"}, {"receipt_version": 2}, {"identity_checksum": "d" * 64}])
def test_receipt_binds_boot_version_and_identity(db, store, tmp_path, bad):
    pid, g, op = _close_op(db, store, tmp_path)
    with pytest.raises(CoordinatorError) as e:
        export(db, store, Quarantine(tmp_path / "q"), pid, op, receipt=receipt(g, **bad))
    assert e.value.code == "receipt_mismatch"


def test_a_managed_full_needs_a_current_identity(db, store, tmp_path):
    pid = new_profile(db, with_identity=False)
    with db["tx"]() as c:
        op0, _ = core.begin_maintenance(c, pid, "initial")
    export(db, store, Quarantine(tmp_path / "q0"), pid, op0, data=b"")
    g = start_runtime(db, pid)
    with db["tx"]() as c:
        op, _ = core.begin_snapshot_operation(c, g.runtime_id, g.fencing_token, "close")
    with pytest.raises(CoordinatorError) as e:
        export(db, store, Quarantine(tmp_path / "q"), pid, op, receipt=receipt(g))
    assert e.value.code == "receipt_mismatch"


def test_a_snapshot_sealed_for_another_identity_version_is_refused(db, store, tmp_path):
    pid = ready_profile(db, store, tmp_path)
    g = start_runtime(db, pid)
    with db["tx"]() as c:
        op, _ = core.begin_snapshot_operation(c, g.runtime_id, g.fencing_token, "checkpoint")
    with pytest.raises(CoordinatorError) as e:  # ciphertext and AAD are internally consistent, the version is not ours
        export(db, store, Quarantine(tmp_path / "q"), pid, op, identity_version=2)
    assert e.value.code == "identity_mismatch"


def _granted(db, pid):
    with db["tx"]() as c:
        g = core.acquire_runtime(c, pid, WORKER)
    with db["tx"]() as c:
        assert core.renew(c, g.runtime_id, g.fencing_token, g.worker_boot_id, 1).accepted
    return g


@pytest.mark.parametrize("evidence,expected", [
    ({"never_started": True, "journal_entry": False}, "recovery_required"),  # missing journal: no positive evidence
    ({"never_started": True, "journal_entry": True, "observed_running": True}, "recovery_required"),  # contradiction
    ({"never_started": True, "journal_entry": True, "observed_running": False}, "ready"),  # journalled, not seen
    ({"never_started": False, "journal_entry": True}, "recovery_required"),
])
def test_never_started_requires_positive_evidence(db, store, tmp_path, evidence, expected):
    """V5-02: once a grant was given, only the agent's journal entry (and no
    contradicting observation) can show the container never ran."""
    pid = ready_profile(db, store, tmp_path)
    g = _granted(db, pid)
    assert stop_runtime(db, g, **evidence) == expected


def test_a_runtime_never_granted_is_never_started_on_the_coordinators_own_record(db, store, tmp_path):
    pid = ready_profile(db, store, tmp_path)
    with db["tx"]() as c:
        g = core.acquire_runtime(c, pid, WORKER)
    assert stop_runtime(db, g, never_started=False, journal_entry=False) == "ready"
    with db["tx"]() as c:
        r = c.execute("SELECT data_state, data_resolution FROM runtime WHERE id = %s", (g.runtime_id,)).fetchone()
    assert r["data_state"] == "never_started" and r["data_resolution"]["basis"] == "never_granted"


def test_a_proof_from_a_stale_agent_instance_is_refused(db, store, tmp_path):
    pid = ready_profile(db, store, tmp_path)
    w = f"w-inst-{uuid.uuid4().hex[:6]}"
    with db["tx"]() as c:
        core.register_worker(c, w, "dev", "arm64", "boot-1", agent_instance="agent-new")
        core.mark_reconciled(c, w, "boot-1", "agent-new")
        g = core.acquire_runtime(c, pid, w)
    with db["tx"]() as c:
        core.revoke_start(c, g.runtime_id)
    base = {"kind": "same_boot", "worker_boot_id": "boot-1", "start_revoked": True, "container_running": False,
            "container_state": "absent"}
    with db["tx"]() as c, pytest.raises(CoordinatorError, match="agent instance"):
        core.confirm_stop(c, g.runtime_id, {**base, "agent_instance": "agent-old"})
    with db["tx"]() as c:
        assert core.confirm_stop(c, g.runtime_id, {**base, "agent_instance": "agent-new"}) == "ready"
