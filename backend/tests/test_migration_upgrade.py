"""V6-01: upgrading a database whose runtimes predate grant tracking (REVIEW_V6 §3).

Real Postgres. The schema is built up to an older migration, runtimes are
written the way that version's coordinator wrote them (raw SQL: today's code
cannot run on the old schema), then the remaining migrations run and today's
coordinator receives stop proofs from today's agent. A NULL
first_granted_at may mean "never granted" only for a runtime the coordinator
tracked from creation; for anything older it means "unknown".
"""

from __future__ import annotations

import contextlib
import os
import secrets
import uuid
from pathlib import Path

import psycopg
import pytest
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from profilehub import db
from profilehub.cli import ensure_workspace, sync_engine_builds
from profilehub.coordinator import core, pipeline
from profilehub.coordinator.store import ObjectStore, Quarantine

pytestmark = pytest.mark.db

V4 = "0004_review_v4_followup.sql"
V5 = "0005_review_v5.sql"
BUILD = "camoufox@156.0.1-beta.36+a1"
WORKER, BOOT, AGENT = "w-upgrade", "boot-U", "agent-U"
DB_URL = os.environ.get("PROFILEHUB_TEST_DATABASE_URL")
# Upgrade paths: straight from the V4-followup schema, or through V5 (0005 already applied).
PATHS = {"v4_to_head": [V4, None], "v4_to_v5_to_head": [V4, V5, None]}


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
    if not DB_URL or not endpoint:
        pytest.skip("needs PROFILEHUB_TEST_DATABASE_URL and an S3 endpoint")
    s = ObjectStore(endpoint, _env("PROFILEHUB_S3_ACCESS_KEY"), _env("PROFILEHUB_S3_SECRET_KEY"),
                    f"ph-upg-{secrets.token_hex(4)}")
    s.ensure_bucket()
    return s


@contextlib.contextmanager
def tx():
    with psycopg.connect(DB_URL, row_factory=dict_row) as conn, conn.transaction():
        yield conn


class Legacy:
    """One database, built to `until`, then upgraded with upgrade()."""

    def __init__(self, store, tmp_path, until: str):
        with psycopg.connect(DB_URL, autocommit=True) as conn:
            conn.execute("DROP SCHEMA public CASCADE; CREATE SCHEMA public;")
        db.migrate(DB_URL, until=until)
        with tx() as c:
            self.ws = ensure_workspace(c, "Upgrade test")["id"]
            # The legacy schema predates the ShardX engine: sync only the two it knows.
            sync_engine_builds(c, paused={}, engines=("camoufox", "fingerprint_chromium"))
            c.execute("INSERT INTO worker (id, worker_class, arch, boot_id, agent_instance, reconciled_at) "
                      "VALUES (%s, 'dev', 'arm64', %s, %s, now())", (WORKER, BOOT, AGENT))
        self.store, self.tmp, self.key = store, tmp_path, secrets.token_bytes(32)

    def profile(self) -> uuid.UUID:
        """A Ready profile with a committed r0 (maintenance path: no runtime columns involved)."""
        with tx() as c:
            pid = c.execute(
                """INSERT INTO browser_profile (workspace_id, name, engine, engine_build_id, target_os,
                       identity_request, lifecycle_state, pending_operation)
                   VALUES (%s, %s, 'camoufox', %s, 'windows', %s, 'maintenance', 'initial') RETURNING id""",
                (self.ws, f"upg-{uuid.uuid4().hex[:8]}", BUILD, Jsonb({}))).fetchone()["id"]
            op, _ = core.begin_maintenance(c, pid, "initial")
        pipeline.export_and_commit(
            tx, self.store, Quarantine(self.tmp / f"q-{pid}"), master_key=self.key, workspace_id=self.ws,
            profile_id=pid, operation_id=op, plaintext=b"", fmt="initial-empty/v1", engine="camoufox",
            engine_build_id=BUILD, identity_version=None)
        return pid

    def old_runtime(self, pid, *, renewals: int, v5_grant_record: bool = False) -> uuid.UUID:
        """What the V4/V5 coordinator wrote: runtime + starting lease, renewed
        `renewals` times (the agent may create its container after the first),
        never activated, so data_state is still 'unstarted'."""
        with tx() as c:
            token = c.execute("UPDATE browser_profile SET lease_seq = lease_seq + 1 WHERE id = %s RETURNING lease_seq",
                              (pid,)).fetchone()["lease_seq"]
            rid = uuid.uuid4()
            c.execute("""INSERT INTO runtime (id, profile_id, worker_id, worker_boot_id, fencing_token, state,
                             base_session_rev) VALUES (%s, %s, %s, %s, %s, 'starting', 0)""",
                      (rid, pid, WORKER, BOOT, token))
            c.execute("""INSERT INTO profile_lease (profile_id, lease_kind, fencing_token, runtime_id, worker_id,
                             worker_boot_id, state, expires_at, base_session_rev, renew_sequence)
                         VALUES (%s, 'runtime', %s, %s, %s, %s, 'starting', now() + interval '60 seconds', 0, %s)""",
                      (pid, token, rid, WORKER, BOOT, renewals))
            if v5_grant_record and renewals:
                c.execute("UPDATE runtime SET first_granted_at = now() WHERE id = %s", (rid,))
            c.execute("UPDATE browser_profile SET lifecycle_state = 'starting' WHERE id = %s", (pid,))
        return rid

    def upgrade(self, until: str | None = None) -> list[str]:
        return db.migrate(DB_URL, until=until)


def stop(rid, **evidence) -> str:
    """Today's agent: start revoked, container removed and inspected absent."""
    with tx() as c:
        core.revoke_start(c, rid)
    proof = {"kind": "same_boot", "worker_boot_id": BOOT, "agent_instance": AGENT, "start_revoked": True,
             "container_running": False, "container_state": "absent", "observed_running": False,
             "journal_entry": False, "never_created": False, "never_started": False, **evidence}
    with tx() as c:
        return core.confirm_stop(c, rid, proof)


def verdict(rid) -> dict:
    with tx() as c:
        return c.execute("SELECT data_state, data_resolution FROM runtime WHERE id = %s", (rid,)).fetchone()


@pytest.mark.parametrize("path", PATHS)
def test_a_legacy_runtime_that_was_granted_but_not_activated_stays_dirty(store, tmp_path, path):
    """REVIEW_V6 §3, the reviewer's path: granted, browser may be up, not activated."""
    first, *rest = PATHS[path]
    L = Legacy(store, tmp_path, first)
    pid = L.profile()
    rid = L.old_runtime(pid, renewals=3)
    for step in rest:
        L.upgrade(step)
    assert stop(rid, observed_running=True) == "recovery_required"  # journal missing, container was seen RUNNING
    v = verdict(rid)
    assert v["data_state"] == "dirty" and v["data_resolution"] is None


@pytest.mark.parametrize("path", PATHS)
def test_a_legacy_runtime_without_verifiable_history_stays_conservative(store, tmp_path, path):
    """No grant visible on the surviving lease, no journal, nothing observed:
    still no positive evidence that it never ran (the lease is not history)."""
    first, *rest = PATHS[path]
    L = Legacy(store, tmp_path, first)
    pid = L.profile()
    rid = L.old_runtime(pid, renewals=0)
    for step in rest:
        L.upgrade(step)
    assert stop(rid) == "recovery_required"
    assert verdict(rid)["data_state"] == "dirty"


def test_a_v5_era_runtime_is_also_untracked_after_the_upgrade(store, tmp_path):
    """Created while 0005 was live: the migration cannot tell whether an old
    writer was still running, so it stays conservative too (REVIEW_V6 §3, quiesce)."""
    L = Legacy(store, tmp_path, V5)
    pid = L.profile()
    rid = L.old_runtime(pid, renewals=0)  # first_granted_at NULL under V5
    L.upgrade()
    assert stop(rid) == "recovery_required"


def test_a_legacy_runtime_with_a_journal_attestation_still_resolves(store, tmp_path):
    """Positive evidence that does not depend on the new column: the agent's
    journal entry says no start was attempted and nothing contradicts it."""
    L = Legacy(store, tmp_path, V4)
    pid = L.profile()
    rid = L.old_runtime(pid, renewals=2)
    L.upgrade()
    assert stop(rid, journal_entry=True, never_created=True, never_started=True) == "ready"
    v = verdict(rid)
    assert v["data_state"] == "never_started" and v["data_resolution"]["basis"] == "agent_journal"


def test_a_new_runtime_never_granted_is_still_never_started(store, tmp_path):
    L = Legacy(store, tmp_path, V4)
    pid = L.profile()
    L.upgrade()
    with tx() as c:
        g = core.acquire_runtime(c, pid, WORKER)
    assert stop(g.runtime_id) == "ready"  # no journal needed: the coordinator never granted it
    v = verdict(g.runtime_id)
    assert v["data_state"] == "never_started" and v["data_resolution"]["basis"] == "never_granted"


def test_a_new_runtime_that_was_granted_needs_positive_evidence(store, tmp_path):
    L = Legacy(store, tmp_path, V4)
    pid = L.profile()
    L.upgrade()
    with tx() as c:
        g = core.acquire_runtime(c, pid, WORKER)
    with tx() as c:
        assert core.renew(c, g.runtime_id, g.fencing_token, g.worker_boot_id, 1).accepted
    assert stop(g.runtime_id) == "recovery_required"
    assert verdict(g.runtime_id)["data_state"] == "dirty"


def test_the_upgrade_keeps_a_recorded_verdict_and_the_audit_lists_it(store, tmp_path):
    """A DB that ran V5 code may already hold a never_granted verdict for a
    legacy runtime. The migration does not rewrite or delete it; the audit
    lists it for an admin (REVIEW_V6 §3)."""
    L = Legacy(store, tmp_path, V4)
    pid = L.profile()
    rid = L.old_runtime(pid, renewals=3)
    L.upgrade(V5)
    with tx() as c:  # what the V5 confirm_stop wrote for it
        c.execute("""UPDATE runtime SET stop_confirmed_at = now(), state = 'stopped', data_state = 'never_started',
                         data_resolved_at = now(), data_resolution = %s WHERE id = %s""",
                  (Jsonb({"basis": "never_granted"}), rid))
        c.execute("DELETE FROM profile_lease WHERE profile_id = %s", (pid,))
    L.upgrade()
    assert verdict(rid)["data_state"] == "never_started"  # unchanged
    with tx() as c:
        rows = core.untracked_never_granted_verdicts(c)
    assert [r["runtime_id"] for r in rows] == [rid] and rows[0]["profile_id"] == pid
