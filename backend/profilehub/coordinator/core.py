"""Lease, fencing and revision coordinator (CLOUD_SYNC_DESIGN §4.3-§5.6).

Every function runs inside the caller's transaction and locks in the fixed
order browser_profile -> profile_lease. Times come from the database clock.

Prototype for spikes S1.3 / S1.6: the product API does not call it until M2
opens. The contract it implements is the one review round 2 approved:

- one runtime per profile, granted only from `ready`, never while any lease
  row exists or a runtime lacks a stop proof; no "expired + 15 s" shortcut;
- renewals carry runtime + token + worker boot id + the next sequence number,
  and an expired or revoked lease is never revived;
- revisions are numbered only at commit, idempotent on the ORIGINAL data
  operation (a recovery attempt resolves to its source operation);
- initial / import / restore / recovery run under a maintenance lease that
  never grants a browser launch;
- a stop proof is (a) same boot id + start revoked + container not running,
  (b) a new boot id + container gone + agent reconciled, or (c) an admin's
  record that the host was really powered off. Nothing else unlocks.

REVIEW_V4_FOLLOWUP adds data resolution: a stop proof says the *process* is
gone, not that the session was saved. Every runtime carries a `data_state`;
a profile is Ready only when no stopped runtime is left `dirty`, i.e. it never
started, its final clean full (close + receipt) committed, or an admin
accepted the last committed head. One data operation binds exactly one
immutable snapshot; a retry reuses it.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any
from uuid import UUID

import psycopg
from psycopg.types.json import Jsonb

RUNTIME_TTL_S = 30
MAINTENANCE_TTL_S = 900
STOP_PROOF_KINDS = ("same_boot", "new_boot", "power_off")
DATA_OPS = ("initial", "checkpoint", "close", "import", "restore")
INITIAL_FORMAT = "initial-empty/v1"
OVERLAY_FORMAT = "storage-state/v1"
RECEIPT_VERSION = 1
SNAPSHOT_FIELDS = ("format", "engine", "engine_build_id", "ciphertext_sha256", "size", "envelope", "receipt",
                   "base_full_rev")


class CoordinatorError(Exception):
    def __init__(self, code: str, message: str = "") -> None:
        super().__init__(f"{code}: {message}" if message else code)
        self.code = code


@dataclass(frozen=True)
class Grant:
    runtime_id: UUID
    profile_id: UUID
    fencing_token: int
    worker_id: str
    worker_boot_id: str
    ttl_s: int
    base_rev: int | None


@dataclass(frozen=True)
class RenewAck:
    accepted: bool
    sequence: int
    ttl_s: int = 0
    reason: str = ""


@dataclass(frozen=True)
class CommitResult:
    rev: int | None
    already_committed: bool
    orphaned: bool = False  # head moved on: snapshot kept as an orphan, profile in conflict


# --- locking and state ----------------------------------------------------------


def _lock(conn: psycopg.Connection, profile_id: UUID) -> tuple[dict, dict | None]:
    profile = conn.execute("SELECT * FROM browser_profile WHERE id = %s FOR UPDATE", (profile_id,)).fetchone()
    if profile is None:
        raise CoordinatorError("profile_not_found")
    lease = conn.execute("SELECT * FROM profile_lease WHERE profile_id = %s FOR UPDATE", (profile_id,)).fetchone()
    return profile, lease


def _unconfirmed_runtime(conn: psycopg.Connection, profile_id: UUID) -> dict | None:
    return conn.execute("SELECT * FROM runtime WHERE profile_id = %s AND stop_confirmed_at IS NULL",
                        (profile_id,)).fetchone()


def _pending_ops(conn: psycopg.Connection, profile_id: UUID) -> list[dict]:
    return conn.execute(
        "SELECT * FROM checkpoint_operation WHERE profile_id = %s AND state = 'pending' ORDER BY created_at",
        (profile_id,)).fetchall()


def recompute_state(conn: psycopg.Connection, profile_id: UUID) -> str:
    """lifecycle_state from facts (§4.4). Caller holds the profile lock."""
    profile = conn.execute("SELECT * FROM browser_profile WHERE id = %s", (profile_id,)).fetchone()
    lease = conn.execute("SELECT * FROM profile_lease WHERE profile_id = %s", (profile_id,)).fetchone()
    pending_operation = None
    if profile["lifecycle_state"] == "conflict":
        state = "conflict"  # sticky until an admin resolves it
    elif profile["lifecycle_state"] == "binding_conflict" and profile["proxy_id"] is None and not profile.get("allow_direct_egress"):
        state = "binding_conflict"  # sticky until an admin assigns a proxy or enables direct egress
    elif lease is not None:
        if lease["state"] == "expired":
            state = "recovery_required"
        elif lease["lease_kind"] == "maintenance":
            state, pending_operation = "maintenance", lease["purpose"]
        else:
            state = {"starting": "starting", "active": "running", "closing": "closing"}[lease["state"]]
    elif _unconfirmed_runtime(conn, profile_id) is not None or any(op["kind"] != "initial" for op in _pending_ops(conn, profile_id)):
        state = "recovery_required"
    elif conn.execute("SELECT 1 FROM runtime WHERE profile_id = %s AND data_state IN ('dirty', 'unstarted')",
                      (profile_id,)).fetchone() is not None:
        # The browser is proven dead, but its last changes were never saved.
        state = "recovery_required"
    elif profile["head_session_rev"] is None:
        state, pending_operation = "maintenance", "initial"
    else:
        state = "ready"
    conn.execute("UPDATE browser_profile SET lifecycle_state = %s, pending_operation = %s, updated_at = now() "
                 "WHERE id = %s", (state, pending_operation, profile_id))
    return state


def _past(conn: psycopg.Connection, ts: Any) -> bool:
    return conn.execute("SELECT now() >= %s AS e", (ts,)).fetchone()["e"]


def _next_token(conn: psycopg.Connection, profile_id: UUID) -> int:
    return conn.execute("UPDATE browser_profile SET lease_seq = lease_seq + 1 WHERE id = %s RETURNING lease_seq",
                        (profile_id,)).fetchone()["lease_seq"]


# --- maintenance operations (initial / import / restore / recovery) ---------------


def begin_maintenance(conn: psycopg.Connection, profile_id: UUID, purpose: str,
                      source_operation_id: UUID | None = None) -> tuple[UUID, int]:
    """Take the exclusive maintenance lease for one operation. Never grants a launch."""
    if purpose not in ("initial", "import", "restore", "recovery"):
        raise CoordinatorError("bad_purpose")
    profile, lease = _lock(conn, profile_id)
    if lease is not None:
        lapsed = lease["state"] == "expired" or _past(conn, lease["expires_at"])
        if lapsed and lease["lease_kind"] == "runtime" and lease["runtime_id"] is not None:
            rt = conn.execute("SELECT stop_confirmed_at FROM runtime WHERE id = %s", (lease["runtime_id"],)).fetchone()
            if rt["stop_confirmed_at"] is None:
                raise CoordinatorError("runtime_unconfirmed", "no stop proof for the previous runtime")
            conn.execute("DELETE FROM profile_lease WHERE profile_id = %s", (profile_id,))
        elif lapsed and lease["lease_kind"] == "maintenance":
            # An interrupted initial/import/restore/recovery continues only as a new
            # recovery attempt of the SAME original data operation, under a new token.
            old = conn.execute("SELECT * FROM checkpoint_operation WHERE operation_id = %s",
                               (lease["operation_id"],)).fetchone()
            original = old["source_operation_id"] if old["kind"] == "recovery" else old["operation_id"]
            if purpose != "recovery" or source_operation_id != original:
                raise CoordinatorError("lease_held", f"expired maintenance lease: continue operation {original} "
                                       "with a recovery attempt")
            if old["kind"] == "recovery" and old["state"] == "pending":
                conn.execute("UPDATE checkpoint_operation SET state = 'superseded', finished_at = now() "
                             "WHERE operation_id = %s", (old["operation_id"],))
            conn.execute("DELETE FROM profile_lease WHERE profile_id = %s", (profile_id,))
        else:
            raise CoordinatorError("lease_held", f"{lease['lease_kind']} lease is {lease['state']}")
    if _unconfirmed_runtime(conn, profile_id) is not None:
        raise CoordinatorError("runtime_unconfirmed", "no stop proof for a runtime of this profile")
    expected_base = profile["head_session_rev"]
    if purpose == "initial":
        if profile["head_session_rev"] is not None:
            raise CoordinatorError("already_initialized")
    elif purpose == "recovery":
        source = conn.execute("SELECT * FROM checkpoint_operation WHERE operation_id = %s AND profile_id = %s",
                              (source_operation_id, profile_id)).fetchone()
        if source is None:
            raise CoordinatorError("bad_source_operation", "unknown source operation")
        if source["kind"] not in DATA_OPS:
            raise CoordinatorError("bad_source_operation", "a recovery attempt points at the original data operation")
        if source["state"] != "pending":
            # Lost ACK: the original already committed (or was orphaned). Resolve, do not redo.
            raise CoordinatorError("source_not_pending", f"source operation is {source['state']}")
        expected_base = source["expected_base_rev"]
    elif profile["lifecycle_state"] != "ready":
        raise CoordinatorError("not_ready", f"profile is {profile['lifecycle_state']}")
    token = _next_token(conn, profile_id)
    op_id = uuid.uuid4()
    conn.execute(
        """INSERT INTO checkpoint_operation (operation_id, profile_id, kind, source_operation_id, fencing_token,
                                             expected_base_rev) VALUES (%s, %s, %s, %s, %s, %s)""",
        (op_id, profile_id, purpose, source_operation_id, token, expected_base))
    conn.execute(
        """INSERT INTO profile_lease (profile_id, lease_kind, fencing_token, operation_id, purpose, state, expires_at)
           VALUES (%s, 'maintenance', %s, %s, %s, 'held', now() + make_interval(secs => %s))""",
        (profile_id, token, op_id, purpose, MAINTENANCE_TTL_S))
    recompute_state(conn, profile_id)
    return op_id, token


# --- runtime lease ---------------------------------------------------------------


def report_images(conn: psycopg.Connection, worker_id: str, image_digests: dict[str, str],
                  capacity_slots: int | None = None, cpu_count: int | None = None) -> None:
    """The runtime image digest per engine on this worker, its slot count and
    its host's CPU count (placement, M2-2; device presets)."""
    conn.execute("""UPDATE worker SET image_digests = %s, capacity_slots = coalesce(%s, capacity_slots),
                        cpu_count = coalesce(%s, cpu_count) WHERE id = %s""",
                 (Jsonb(image_digests), capacity_slots, cpu_count, worker_id))


HOST_OSES = ("linux", "windows", "macos")


def register_worker(conn: psycopg.Connection, worker_id: str, worker_class: str, arch: str, boot_id: str,
                    agent_instance: str | None = None, host_os: str = "linux") -> None:
    """A worker (re)connects. A new boot id OR a new agent process must
    reconcile its containers again before it takes any start.

    A desktop worker (ADR-006) belongs to the person its credential was paired
    with: the owner comes from the credential, never from the agent."""
    if host_os not in HOST_OSES:
        raise CoordinatorError("bad_host_os", f"unknown host OS {host_os!r}")
    owners = {r["owner_operator_id"] for r in conn.execute(
        "SELECT owner_operator_id FROM worker_credential WHERE worker_id = %s AND revoked_at IS NULL",
        (worker_id,)).fetchall()}
    if len(owners) > 1:
        raise CoordinatorError("worker_owner_conflict", "this worker's credentials name different owners")
    owner = next(iter(owners), None)
    if (host_os == "linux") != (owner is None):
        raise CoordinatorError("worker_owner_mismatch", "a desktop agent needs a credential paired with a person; "
                                                        "a Linux worker must not have one")
    conn.execute(
        """INSERT INTO worker (id, worker_class, arch, boot_id, agent_instance, host_os, owner_operator_id)
           VALUES (%s, %s, %s, %s, %s, %s, %s)
           ON CONFLICT (id) DO UPDATE SET boot_id = EXCLUDED.boot_id, agent_instance = EXCLUDED.agent_instance,
               worker_class = EXCLUDED.worker_class, arch = EXCLUDED.arch, host_os = EXCLUDED.host_os,
               owner_operator_id = EXCLUDED.owner_operator_id, last_seen_at = now(),
               reconciled_at = CASE WHEN worker.boot_id = EXCLUDED.boot_id
                                     AND worker.agent_instance IS NOT DISTINCT FROM EXCLUDED.agent_instance
                                    THEN worker.reconciled_at END""",
        (worker_id, worker_class, arch, boot_id, agent_instance, host_os, owner))


def mark_reconciled(conn: psycopg.Connection, worker_id: str, boot_id: str, agent_instance: str | None = None) -> None:
    conn.execute("UPDATE worker SET reconciled_at = now() WHERE id = %s AND boot_id = %s "
                 "AND agent_instance IS NOT DISTINCT FROM %s", (worker_id, boot_id, agent_instance))


def unconfirmed_runtimes(conn: psycopg.Connection, worker_id: str) -> list[dict]:
    """Runtimes the coordinator still holds against this worker (for reconcile)."""
    return conn.execute("SELECT id, profile_id, fencing_token, worker_boot_id, data_state FROM runtime "
                        "WHERE worker_id = %s AND stop_confirmed_at IS NULL", (worker_id,)).fetchall()


def acquire_runtime(conn: psycopg.Connection, profile_id: UUID, worker_id: str) -> Grant:
    profile, lease = _lock(conn, profile_id)
    if lease is not None:
        raise CoordinatorError("lease_held", f"{lease['lease_kind']} lease is {lease['state']}")
    if profile["lifecycle_state"] != "ready":
        raise CoordinatorError("not_ready", f"profile is {profile['lifecycle_state']}")
    if _unconfirmed_runtime(conn, profile_id) is not None:
        raise CoordinatorError("runtime_unconfirmed")
    worker = conn.execute("SELECT * FROM worker WHERE id = %s", (worker_id,)).fetchone()
    if worker is None or worker["reconciled_at"] is None:
        raise CoordinatorError("worker_not_reconciled", "the worker must reconcile before it takes a start")
    token = _next_token(conn, profile_id)
    runtime_id = uuid.uuid4()
    conn.execute(
        """INSERT INTO runtime (id, profile_id, worker_id, worker_boot_id, fencing_token, state, base_session_rev,
                                grant_tracked)
           VALUES (%s, %s, %s, %s, %s, 'starting', %s, true)""",
        (runtime_id, profile_id, worker_id, worker["boot_id"], token, profile["head_session_rev"]))
    conn.execute(
        """INSERT INTO profile_lease (profile_id, lease_kind, fencing_token, runtime_id, worker_id, worker_boot_id,
                                      state, expires_at, base_session_rev)
           VALUES (%s, 'runtime', %s, %s, %s, %s, 'starting', now() + make_interval(secs => %s), %s)""",
        (profile_id, token, runtime_id, worker_id, worker["boot_id"], RUNTIME_TTL_S, profile["head_session_rev"]))
    recompute_state(conn, profile_id)
    return Grant(runtime_id, profile_id, token, worker_id, worker["boot_id"], RUNTIME_TTL_S, profile["head_session_rev"])


def _runtime_lease(conn: psycopg.Connection, runtime_id: UUID) -> tuple[dict, dict, dict | None]:
    rt = conn.execute("SELECT * FROM runtime WHERE id = %s", (runtime_id,)).fetchone()
    if rt is None:
        raise CoordinatorError("runtime_not_found")
    profile, lease = _lock(conn, rt["profile_id"])
    return rt, profile, lease


def renew(conn: psycopg.Connection, runtime_id: UUID, token: int, boot_id: str, sequence: int) -> RenewAck:
    """Extend a live runtime lease. Never revives an expired or revoked one."""
    rt, _profile, lease = _runtime_lease(conn, runtime_id)

    def refuse(reason: str) -> RenewAck:
        return RenewAck(False, lease["renew_sequence"] if lease else -1, 0, reason)

    if lease is None or lease["lease_kind"] != "runtime" or lease["runtime_id"] != runtime_id:
        return refuse("no_lease")
    if lease["fencing_token"] != token or lease["worker_boot_id"] != boot_id:
        return refuse("stale_token")
    if lease["state"] not in ("starting", "active", "closing"):
        return refuse(f"lease_{lease['state']}")
    if lease["start_revoked_at"] is not None:
        return refuse("start_revoked")
    expired = conn.execute("SELECT now() >= %s AS e", (lease["expires_at"],)).fetchone()["e"]
    if expired:
        return refuse("expired")
    # Strictly increasing, gaps allowed: a lost request does not fence the
    # runtime, while a replayed or reordered (older) request is refused.
    if sequence <= lease["renew_sequence"]:
        return refuse("bad_sequence")
    conn.execute(
        """UPDATE profile_lease SET renew_sequence = %s, renewed_at = now(),
               expires_at = now() + make_interval(secs => %s) WHERE profile_id = %s""",
        (sequence, RUNTIME_TTL_S, rt["profile_id"]))
    # From here on an agent may create a container: "never started" needs the agent's journal.
    conn.execute("UPDATE runtime SET first_granted_at = coalesce(first_granted_at, now()) WHERE id = %s", (runtime_id,))
    return RenewAck(True, sequence, RUNTIME_TTL_S)


def activate(conn: psycopg.Connection, runtime_id: UUID, token: int, *,
             remote_url: str | None = None, remote_token_secret_id: UUID | None = None) -> None:
    rt, _profile, lease = _runtime_lease(conn, runtime_id)
    if lease is None or lease["fencing_token"] != token or lease["state"] != "starting" or lease["start_revoked_at"]:
        raise CoordinatorError("cannot_activate")
    if _past(conn, lease["expires_at"]):
        raise CoordinatorError("lease_expired")
    if rt["state"] != "starting":
        raise CoordinatorError("cannot_activate", f"runtime is {rt['state']}")  # e.g. fenced after a failed launch
    conn.execute("UPDATE profile_lease SET state = 'active' WHERE profile_id = %s", (rt["profile_id"],))
    conn.execute(
        """UPDATE runtime SET state = 'running',
               data_state = CASE WHEN data_state = 'unstarted' THEN 'dirty' ELSE data_state END,
               remote_url = coalesce(%s, remote_url),
               remote_token_secret_id = coalesce(%s, remote_token_secret_id)
           WHERE id = %s""",
        (remote_url, remote_token_secret_id, runtime_id))
    # Cookies imported from a file that this launch loaded (worker_ops.launch_material) are in the browser now.
    conn.execute("UPDATE cookie_import SET applied_at = now() WHERE runtime_id = %s AND applied_at IS NULL "
                 "AND cancelled_at IS NULL", (runtime_id,))
    recompute_state(conn, rt["profile_id"])


def begin_snapshot_operation(conn: psycopg.Connection, runtime_id: UUID, token: int, kind: str) -> tuple[UUID, int | None]:
    """checkpoint or close: expected base = the head this runtime confirmed."""
    if kind not in ("checkpoint", "close"):
        raise CoordinatorError("bad_kind")
    rt, profile, lease = _runtime_lease(conn, runtime_id)
    allowed = ("active",) if kind == "checkpoint" else ("active", "closing")
    if lease is None or lease["fencing_token"] != token or lease["state"] not in allowed or lease["start_revoked_at"]:
        raise CoordinatorError("no_valid_lease")
    if _past(conn, lease["expires_at"]):
        raise CoordinatorError("lease_expired")
    if rt["data_state"] == "final_committed":
        raise CoordinatorError("runtime_finalized", "the final snapshot of this runtime is committed")
    pending = [op for op in _pending_ops(conn, rt["profile_id"]) if op["runtime_id"] == runtime_id]
    if kind == "close" and pending and all(op["kind"] == "checkpoint" and op["fencing_token"] == token
                                           for op in pending):
        # The close's full contains everything an unfinished checkpoint of this same
        # runtime held: that checkpoint is abandoned (it can never commit later), so a
        # stuck checkpoint never turns a clean close into an unclean one.
        ids = [op["operation_id"] for op in pending]
        conn.execute("UPDATE checkpoint_operation SET state = 'abandoned', finished_at = now() WHERE operation_id = ANY(%s)",
                     (ids,))
        conn.execute("""UPDATE session_snapshot SET status = 'orphan' WHERE operation_id = ANY(%s)
                        AND status IN ('uploading', 'uploaded', 'quarantined')""", (ids,))
        pending = []
    if pending:
        raise CoordinatorError("pipeline_busy", "one snapshot pipeline per profile")
    op_id = uuid.uuid4()
    conn.execute(
        """INSERT INTO checkpoint_operation (operation_id, profile_id, kind, runtime_id, worker_boot_id,
                                             fencing_token, expected_base_rev)
           VALUES (%s, %s, %s, %s, %s, %s, %s)""",
        (op_id, rt["profile_id"], kind, runtime_id, rt["worker_boot_id"], token, profile["head_session_rev"]))
    if kind == "close":
        conn.execute("UPDATE profile_lease SET state = 'closing' WHERE profile_id = %s", (rt["profile_id"],))
        conn.execute("UPDATE runtime SET state = 'closing' WHERE id = %s", (runtime_id,))
        recompute_state(conn, rt["profile_id"])
    return op_id, profile["head_session_rev"]


# --- snapshots and commit ----------------------------------------------------------


def _check_receipt(conn: psycopg.Connection, op: dict, receipt: dict[str, Any]) -> None:
    """A clean-close receipt (written atomically by the runner) must belong to
    exactly this profile, runtime, generation, worker boot, build and current
    identity (V4-02, V5-01). No field may be skipped: a profile without a
    current identity cannot have a managed full."""
    if op["kind"] != "close" or op["runtime_id"] is None:
        raise CoordinatorError("receipt_mismatch", "only a runtime's close operation carries a clean-close receipt")
    profile = conn.execute("SELECT engine, engine_build_id FROM browser_profile WHERE id = %s",
                           (op["profile_id"],)).fetchone()
    identity = conn.execute("SELECT checksum FROM identity_version WHERE profile_id = %s AND is_current",
                            (op["profile_id"],)).fetchone()
    if identity is None:
        raise CoordinatorError("receipt_mismatch", "profile has no current identity")
    expected = {"receipt_version": RECEIPT_VERSION, "clean": True, "runtime_id": str(op["runtime_id"]),
                "profile_id": str(op["profile_id"]), "fencing_token": op["fencing_token"],
                "boot_id": op["worker_boot_id"], "engine": profile["engine"], "build": profile["engine_build_id"],
                "identity_checksum": identity["checksum"]}
    wrong = [k for k in expected if receipt.get(k) != expected[k]]
    if wrong:
        raise CoordinatorError("receipt_mismatch", f"receipt does not match: {', '.join(wrong)}")


def _full_format(conn: psycopg.Connection, engine_build_id: str) -> str:
    return conn.execute("SELECT snapshot_format FROM engine_build WHERE id = %s",
                        (engine_build_id,)).fetchone()["snapshot_format"]


def _validate_snapshot(conn: psycopg.Connection, op: dict, *, fmt: str, engine: str, engine_build_id: str,
                       envelope: dict[str, Any], receipt: dict[str, Any] | None, base_full_rev: int | None) -> str:
    """One table for every snapshot kind (V5-03), checked at registration and
    again before a commit. Returns the kind: initial, overlay or full."""
    profile = conn.execute("SELECT engine, engine_build_id, current_identity_version FROM browser_profile WHERE id = %s",
                           (op["profile_id"],)).fetchone()
    if engine != profile["engine"] or engine_build_id != profile["engine_build_id"]:
        raise CoordinatorError("build_mismatch", f"snapshot is {engine_build_id}, profile is {profile['engine_build_id']}")
    if (profile["current_identity_version"] is not None
            and envelope.get("identity_version") != profile["current_identity_version"]):
        raise CoordinatorError("identity_mismatch", "snapshot sealed for another identity version")
    full_fmt = _full_format(conn, profile["engine_build_id"])
    if fmt == INITIAL_FORMAT:
        if op["kind"] != "initial" or base_full_rev is not None or receipt is not None:
            raise CoordinatorError("bad_snapshot_kind",
                                   "initial-empty belongs only to the initial operation, without base or receipt")
        return "initial"
    if fmt == OVERLAY_FORMAT:
        if op["kind"] not in ("checkpoint", "close") or receipt is not None:
            raise CoordinatorError("bad_snapshot_kind", "an overlay is a checkpoint; it never carries a clean-close receipt")
        if base_full_rev is None:
            raise CoordinatorError("bad_lineage", "an overlay needs the full (or r0) it applies on")
        base = conn.execute(
            """SELECT s.format, s.base_full_rev, s.engine_build_id, s.envelope FROM session_revision r
               JOIN session_snapshot s ON s.snapshot_id = r.snapshot_id WHERE r.profile_id = %s AND r.rev = %s""",
            (op["profile_id"], base_full_rev)).fetchone()
        if base is None or base["format"] not in (full_fmt, INITIAL_FORMAT) or base["base_full_rev"] is not None:
            raise CoordinatorError("bad_lineage", f"r{base_full_rev} is not a committed full or r0 of this profile")
        if op["expected_base_rev"] is None or base_full_rev > op["expected_base_rev"]:
            raise CoordinatorError("bad_lineage", "an overlay cannot sit on a revision newer than its base")
        if base["engine_build_id"] != engine_build_id:
            raise CoordinatorError("bad_lineage", "the overlay and its full come from different builds")
        if base["envelope"].get("identity_version") != envelope.get("identity_version"):
            raise CoordinatorError("bad_lineage", "the overlay and its full belong to different identity versions")
        return "overlay"
    if fmt == full_fmt:
        if op["kind"] not in ("close", "import", "restore") or base_full_rev is not None:
            raise CoordinatorError("bad_snapshot_kind", "a full stands alone and belongs to a close, import or restore")
        if op["kind"] == "close":
            if receipt is None:
                raise CoordinatorError("bad_snapshot_kind", "a full from a runtime needs its clean-close receipt")
            _check_receipt(conn, op, receipt)
        elif receipt is not None:
            raise CoordinatorError("bad_snapshot_kind", "only a runtime's close carries a receipt")
        return "full"
    raise CoordinatorError("bad_snapshot_kind", f"format {fmt} is not initial, overlay or this build's full ({full_fmt})")


def register_snapshot(conn: psycopg.Connection, operation_id: UUID, snapshot_id: UUID, *, fmt: str, engine: str,
                      engine_build_id: str, object_key: str | None, ciphertext_sha256: str, size: int,
                      envelope: dict[str, Any], status: str, receipt: dict[str, Any] | None = None,
                      base_full_rev: int | None = None) -> dict:
    """Bind the operation's one immutable snapshot, or confirm a retry of it.

    The first registration binds; any later call must describe the same bytes
    and metadata. A different snapshot for the same operation is refused
    (`snapshot_conflict`, naming the bound one) so a retry reuses the artifact."""
    if status not in ("uploaded", "quarantined"):
        raise CoordinatorError("bad_status")
    op = conn.execute("SELECT * FROM checkpoint_operation WHERE operation_id = %s FOR UPDATE",
                      (operation_id,)).fetchone()
    if op is None:
        raise CoordinatorError("operation_not_found")
    if op["kind"] not in DATA_OPS:
        raise CoordinatorError("bad_operation", "snapshots belong to the original data operation")
    wanted = {"format": fmt, "engine": engine, "engine_build_id": engine_build_id,
              "ciphertext_sha256": ciphertext_sha256, "size": size, "envelope": envelope, "receipt": receipt,
              "base_full_rev": base_full_rev}
    if op["snapshot_id"] is not None and op["snapshot_id"] != snapshot_id:
        raise CoordinatorError("snapshot_conflict", f"operation is bound to snapshot {op['snapshot_id']}")
    existing = conn.execute("SELECT * FROM session_snapshot WHERE snapshot_id = %s", (snapshot_id,)).fetchone()
    if existing is not None:
        diff = [k for k in SNAPSHOT_FIELDS if existing[k] != wanted[k]]
        if existing["operation_id"] != operation_id or diff:
            raise CoordinatorError("snapshot_mismatch", f"same snapshot id, different {', '.join(diff) or 'operation'}")
        if status == "uploaded" and existing["status"] == "quarantined":
            conn.execute("UPDATE session_snapshot SET status = 'uploaded', object_key = %s WHERE snapshot_id = %s",
                         (object_key, snapshot_id))
        elif status == "uploaded" and existing["object_key"] not in (None, object_key):
            raise CoordinatorError("snapshot_mismatch", "different object key")
        return conn.execute("SELECT * FROM session_snapshot WHERE snapshot_id = %s", (snapshot_id,)).fetchone()
    if op["state"] != "pending":
        raise CoordinatorError("operation_finished", f"operation is {op['state']}")
    _validate_snapshot(conn, op, fmt=fmt, engine=engine, engine_build_id=engine_build_id, envelope=envelope,
                       receipt=receipt, base_full_rev=base_full_rev)
    conn.execute(
        """INSERT INTO session_snapshot (snapshot_id, operation_id, profile_id, runtime_id, fencing_token,
               expected_base_rev, kind, format, engine, engine_build_id, object_key, envelope, ciphertext_sha256,
               size, status, receipt, base_full_rev)
           VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)""",
        (snapshot_id, operation_id, op["profile_id"], op["runtime_id"], op["fencing_token"], op["expected_base_rev"],
         op["kind"], fmt, engine, engine_build_id, object_key, Jsonb(envelope), ciphertext_sha256, size, status,
         Jsonb(receipt) if receipt is not None else None, base_full_rev))
    conn.execute("UPDATE checkpoint_operation SET snapshot_id = %s WHERE operation_id = %s", (snapshot_id, operation_id))
    return conn.execute("SELECT * FROM session_snapshot WHERE snapshot_id = %s", (snapshot_id,)).fetchone()


def bound_snapshot(conn: psycopg.Connection, operation_id: UUID) -> dict | None:
    """The snapshot bound to an operation's original data operation, if any."""
    op = conn.execute("SELECT * FROM checkpoint_operation WHERE operation_id = %s", (operation_id,)).fetchone()
    if op is None:
        raise CoordinatorError("operation_not_found")
    data_op_id = op["source_operation_id"] if op["kind"] == "recovery" else operation_id
    return conn.execute("SELECT s.* FROM checkpoint_operation o JOIN session_snapshot s ON s.snapshot_id = o.snapshot_id "
                        "WHERE o.operation_id = %s", (data_op_id,)).fetchone()


def commit(conn: psycopg.Connection, operation_id: UUID) -> CommitResult:
    """§4.3. Idempotent on the original data operation."""
    op = conn.execute("SELECT * FROM checkpoint_operation WHERE operation_id = %s", (operation_id,)).fetchone()
    if op is None:
        raise CoordinatorError("operation_not_found")
    profile, lease = _lock(conn, op["profile_id"])
    data_op_id = op["source_operation_id"] if op["kind"] == "recovery" else operation_id
    data_op = conn.execute("SELECT * FROM checkpoint_operation WHERE operation_id = %s", (data_op_id,)).fetchone()

    # 1) the original data operation already committed (lost ACK): same answer, nothing new.
    done = conn.execute("SELECT rev FROM session_revision WHERE operation_id = %s", (data_op_id,)).fetchone()
    if done is not None:
        if op["kind"] == "recovery" and op["state"] == "pending":
            conn.execute("UPDATE checkpoint_operation SET state = 'resolved_already_committed', finished_at = now() "
                         "WHERE operation_id = %s", (operation_id,))
        _release_maintenance(conn, op["profile_id"], operation_id)
        recompute_state(conn, op["profile_id"])
        return CommitResult(done["rev"], True)
    if data_op["state"] == "orphaned":
        return CommitResult(None, False, orphaned=True)  # same answer as the first time
    if data_op["state"] != "pending" or op["state"] != "pending":
        raise CoordinatorError("operation_finished", f"operation is {op['state'] if op['state'] != 'pending' else data_op['state']}")

    # 2) validity of the lease that authorises this attempt
    if op["kind"] in ("checkpoint", "close"):
        if (lease is None or lease["lease_kind"] != "runtime" or lease["fencing_token"] != op["fencing_token"]
                or lease["runtime_id"] != op["runtime_id"] or lease["worker_boot_id"] != op["worker_boot_id"]
                or lease["state"] not in ("active", "closing")):
            raise CoordinatorError("lease_invalid", "runtime lease no longer authorises this commit")
        if _past(conn, lease["expires_at"]):
            raise CoordinatorError("lease_expired")
    else:
        if (lease is None or lease["lease_kind"] != "maintenance" or lease["operation_id"] != operation_id
                or lease["fencing_token"] != op["fencing_token"] or lease["state"] != "held"):
            raise CoordinatorError("lease_invalid", "maintenance lease no longer authorises this commit")
        if _past(conn, lease["expires_at"]):
            raise CoordinatorError("lease_expired")
        if _unconfirmed_runtime(conn, op["profile_id"]) is not None:
            raise CoordinatorError("runtime_unconfirmed")

    snap = conn.execute("SELECT * FROM session_snapshot WHERE snapshot_id = %s", (data_op["snapshot_id"],)).fetchone()
    if snap is None or snap["status"] not in ("uploaded", "quarantined") or not snap["ciphertext_sha256"]:
        raise CoordinatorError("snapshot_not_ready")
    if snap["status"] != "uploaded":
        raise CoordinatorError("snapshot_not_uploaded", "upload and verify the quarantined copy first")
    snap_kind = _validate_snapshot(conn, data_op, fmt=snap["format"], engine=snap["engine"],
                                   engine_build_id=snap["engine_build_id"], envelope=snap["envelope"],
                                   receipt=snap["receipt"], base_full_rev=snap["base_full_rev"])

    # 3) head CAS against the base the original operation captured
    head = profile["head_session_rev"]
    if data_op["kind"] == "initial":
        ok = head is None and data_op["expected_base_rev"] is None
    else:
        ok = head is not None and head == data_op["expected_base_rev"]
    if not ok:
        conn.execute("UPDATE session_snapshot SET status = 'orphan' WHERE snapshot_id = %s", (snap["snapshot_id"],))
        conn.execute("UPDATE checkpoint_operation SET state = 'orphaned', finished_at = now() "
                     "WHERE operation_id IN (%s, %s)", (data_op_id, operation_id))
        conn.execute("UPDATE browser_profile SET lifecycle_state = 'conflict', state_reason = 'base_mismatch' "
                     "WHERE id = %s", (op["profile_id"],))
        if op["kind"] in ("recovery", "import", "restore"):
            _release_maintenance(conn, op["profile_id"], operation_id)
        # Returned, not raised: the orphan and the conflict must be committed.
        return CommitResult(None, False, orphaned=True)

    rev = 0 if data_op["kind"] == "initial" else head + 1
    conn.execute(
        """INSERT INTO session_revision (profile_id, rev, snapshot_id, operation_id, kind, committed_by)
           VALUES (%s, %s, %s, %s, %s, %s)""",
        (op["profile_id"], rev, snap["snapshot_id"], data_op_id, data_op["kind"], str(operation_id)))
    conn.execute("UPDATE session_snapshot SET status = 'committed' WHERE snapshot_id = %s", (snap["snapshot_id"],))
    conn.execute("UPDATE checkpoint_operation SET state = 'committed', finished_at = now() "
                 "WHERE operation_id IN (%s, %s)", (data_op_id, operation_id))
    conn.execute(
        """UPDATE browser_profile SET head_session_rev = %s, last_commit_at = now(),
               engine_locked_at = coalesce(engine_locked_at, now()), state_reason = NULL WHERE id = %s""",
        (rev, op["profile_id"]))
    if data_op["kind"] == "close" and snap_kind == "full":
        # The runtime's final clean full is now the head: its session is saved.
        conn.execute(
            """UPDATE runtime SET data_state = 'final_committed', data_resolved_at = now(), data_resolution = %s
               WHERE id = %s AND data_state IN ('unstarted', 'dirty')""",
            (Jsonb({"rev": rev, "operation_id": str(data_op_id)}), data_op["runtime_id"]))
    _release_maintenance(conn, op["profile_id"], operation_id)
    recompute_state(conn, op["profile_id"])
    return CommitResult(rev, False)


def _release_maintenance(conn: psycopg.Connection, profile_id: UUID, operation_id: UUID) -> None:
    conn.execute("DELETE FROM profile_lease WHERE profile_id = %s AND lease_kind = 'maintenance' AND operation_id = %s",
                 (profile_id, operation_id))


# --- stop, fencing, expiry ------------------------------------------------------------


def revoke_start(conn: psycopg.Connection, runtime_id: UUID) -> None:
    """First step of any stop/fence: no queued or late start may run after this."""
    rt, _profile, lease = _runtime_lease(conn, runtime_id)
    if lease is not None and lease["runtime_id"] == runtime_id and lease["start_revoked_at"] is None:
        conn.execute("UPDATE profile_lease SET start_revoked_at = now() WHERE profile_id = %s", (rt["profile_id"],))


def mark_fenced(conn: psycopg.Connection, runtime_id: UUID, reason: str) -> None:
    rt, _profile, _lease = _runtime_lease(conn, runtime_id)
    if rt["stop_confirmed_at"] is None:
        conn.execute("UPDATE runtime SET state = 'fenced', stop_reason = %s WHERE id = %s", (reason, runtime_id))


def confirm_stop(conn: psycopg.Connection, runtime_id: UUID, evidence: dict[str, Any]) -> str:
    """Accept a stop proof (§5.6 a/b/c). Returns the profile's new state.

    The proof is about the process. The data verdict is separate: only a
    runtime whose container provably never existed or never ran (agent-attested,
    journalled before the fact) resolves as never_started;
    any other runtime that has not committed its final clean full stays dirty
    (recovery_required) until recovery or an admin resolves it."""
    rt, _profile, lease = _runtime_lease(conn, runtime_id)
    if rt["stop_confirmed_at"] is not None:
        return recompute_state(conn, rt["profile_id"])  # proof already accepted: same answer
    kind = evidence.get("kind")
    if kind not in STOP_PROOF_KINDS:
        raise CoordinatorError("bad_evidence", "unknown stop proof kind")
    worker = conn.execute("SELECT * FROM worker WHERE id = %s", (rt["worker_id"],)).fetchone()
    if kind == "same_boot":
        if evidence.get("worker_boot_id") != rt["worker_boot_id"]:
            raise CoordinatorError("bad_evidence", "boot id differs: use new_boot")
        if not evidence.get("start_revoked"):
            raise CoordinatorError("bad_evidence", "start must be revoked on the agent first")
        if evidence.get("container_running") is not False:
            raise CoordinatorError("bad_evidence", "container still running or unknown")
        if evidence.get("container_state") not in (None, "absent"):
            raise CoordinatorError("bad_evidence", f"container is {evidence.get('container_state')}")
        revoked = lease is not None and lease["runtime_id"] == runtime_id and lease["start_revoked_at"] is not None
        if lease is not None and lease["runtime_id"] == runtime_id and not revoked:
            raise CoordinatorError("bad_evidence", "start not revoked in the coordinator")
    if kind in ("same_boot", "new_boot") and worker is not None and worker["agent_instance"] is not None \
            and evidence.get("agent_instance") != worker["agent_instance"]:
        raise CoordinatorError("bad_evidence", "proof from an agent instance that is not the worker's current one")
    if kind == "new_boot":
        if evidence.get("worker_boot_id") in (None, rt["worker_boot_id"]):
            raise CoordinatorError("bad_evidence", "boot id unchanged")
        if worker is None or worker["boot_id"] != evidence["worker_boot_id"] or worker["reconciled_at"] is None:
            raise CoordinatorError("bad_evidence", "worker has not reconciled after the reboot")
        if evidence.get("container_running") is not False:
            raise CoordinatorError("bad_evidence", "old container still present and running")
    elif kind == "power_off":
        if not evidence.get("admin_id") or not evidence.get("provider_record"):
            raise CoordinatorError("bad_evidence", "admin and provider record required")
    # "Never started" needs positive evidence (V5-02): the coordinator's own
    # record that no agent ever held a grant, or the agent's durable journal
    # entry saying no start was attempted, with no contradicting observation.
    # The coordinator's record counts only for a runtime tracked from creation;
    # an older row's NULL means "unknown" (V6-01, migration 0006).
    never_granted = rt["grant_tracked"] and rt["first_granted_at"] is None
    agent_attests = (kind != "power_off" and evidence.get("journal_entry") is True
                     and evidence.get("observed_running") is False
                     and (evidence.get("never_created") is True or evidence.get("never_started") is True))
    never = rt["data_state"] == "unstarted" and (never_granted or agent_attests)
    basis = "never_granted" if never_granted else ("agent_journal" if agent_attests else None)
    secret_to_delete = rt.get("remote_token_secret_id")
    conn.execute(
        """UPDATE runtime SET stop_confirmed_at = now(), stop_evidence = %s,
               state = CASE WHEN state = 'fenced' THEN 'fenced' ELSE 'stopped' END,
               remote_url = NULL, remote_token_secret_id = NULL,
               data_resolved_at = CASE WHEN data_state = 'unstarted' AND %s THEN now() ELSE data_resolved_at END,
               data_resolution = CASE WHEN data_state = 'unstarted' AND %s THEN %s ELSE data_resolution END,
               data_state = CASE WHEN data_state = 'unstarted' THEN %s ELSE data_state END
           WHERE id = %s""",
        (Jsonb(evidence), never, never, Jsonb({"basis": basis}), "never_started" if never else "dirty", runtime_id))
    if secret_to_delete is not None:
        conn.execute("DELETE FROM secret WHERE id = %s", (secret_to_delete,))
    if lease is not None and lease["runtime_id"] == runtime_id:
        conn.execute("DELETE FROM profile_lease WHERE profile_id = %s", (rt["profile_id"],))
    return recompute_state(conn, rt["profile_id"])



def untracked_never_granted_verdicts(conn: psycopg.Connection) -> list[dict]:
    """V6-01 audit (read-only): runtimes resolved never_started on the basis of
    a NULL first_granted_at although grant history was not tracked for them.
    Such a verdict may hide a session that ran; an admin reviews each one
    (recovery or audited accept-loss). Nothing is changed here."""
    return conn.execute(
        """SELECT r.id AS runtime_id, r.profile_id, p.name AS profile_name, r.worker_id, r.started_at,
                  r.stop_confirmed_at, r.data_resolved_at, p.lifecycle_state
             FROM runtime r JOIN browser_profile p ON p.id = r.profile_id
            WHERE NOT r.grant_tracked AND r.data_state = 'never_started'
              AND r.data_resolution->>'basis' = 'never_granted'
            ORDER BY r.data_resolved_at""").fetchall()

def expire_leases(conn: psycopg.Connection) -> list[UUID]:
    """Coordinator tick: past-deadline leases become `expired` (never renewed again)."""
    rows = conn.execute(
        "SELECT profile_id FROM profile_lease WHERE state <> 'expired' AND expires_at <= now()").fetchall()
    out = []
    for row in rows:
        _profile, lease = _lock(conn, row["profile_id"])
        # Re-check under the lock: a renewal may have moved expires_at since the scan.
        if lease is None or lease["state"] == "expired" or not _past(conn, lease["expires_at"]):
            continue
        conn.execute("UPDATE profile_lease SET state = 'expired' WHERE profile_id = %s", (row["profile_id"],))
        if lease["runtime_id"]:
            conn.execute("UPDATE runtime SET state = 'unknown' WHERE id = %s AND stop_confirmed_at IS NULL",
                         (lease["runtime_id"],))
        recompute_state(conn, row["profile_id"])
        out.append(row["profile_id"])
    return out


def accept_head(conn: psycopg.Connection, profile_id: UUID, admin_id: UUID, note: str) -> str:
    """Admin accepts the last committed head and the loss of later changes
    (audited by the caller). It resolves the *session* only: a base-mismatch
    conflict is settled in favour of the head, a binding conflict stays."""
    profile, lease = _lock(conn, profile_id)
    if lease is not None:
        raise CoordinatorError("lease_held")
    if _unconfirmed_runtime(conn, profile_id) is not None:
        raise CoordinatorError("runtime_unconfirmed", "a stop proof is still required")
    if profile["head_session_rev"] is None:
        raise CoordinatorError("no_head", "nothing committed to fall back to")
    resolution = Jsonb({"by": str(admin_id), "note": note[:200], "head": profile["head_session_rev"]})
    conn.execute("UPDATE checkpoint_operation SET state = 'abandoned', finished_at = now() "
                 "WHERE profile_id = %s AND state = 'pending' AND kind <> 'initial'", (profile_id,))
    conn.execute("UPDATE session_snapshot SET status = 'orphan' WHERE profile_id = %s AND status IN "
                 "('uploading', 'uploaded', 'quarantined')", (profile_id,))
    conn.execute("""UPDATE runtime SET data_state = 'accepted_loss', data_resolved_at = now(), data_resolution = %s
                    WHERE profile_id = %s AND data_state IN ('dirty', 'unstarted')""", (resolution, profile_id))
    if profile["lifecycle_state"] == "conflict":
        conn.execute("UPDATE browser_profile SET lifecycle_state = 'recovery_required' WHERE id = %s", (profile_id,))
    conn.execute("UPDATE browser_profile SET state_reason = %s WHERE id = %s",
                 (f"accepted_head_by_admin:{admin_id}:{note[:80]}", profile_id))
    return recompute_state(conn, profile_id)


def resolve_operation(conn: psycopg.Connection, operation_id: UUID) -> dict[str, Any]:
    """What happened to an operation whose ACK was lost. An agent asks this
    before it exports again or starts any recovery attempt (§4.3)."""
    op = conn.execute("SELECT * FROM checkpoint_operation WHERE operation_id = %s", (operation_id,)).fetchone()
    if op is None:
        raise CoordinatorError("operation_not_found")
    rev = conn.execute("SELECT rev FROM session_revision WHERE operation_id = %s", (operation_id,)).fetchone()
    snap = bound_snapshot(conn, operation_id)
    return {"state": op["state"], "rev": rev["rev"] if rev else None, "kind": op["kind"],
            "snapshot_id": snap["snapshot_id"] if snap else None, "snapshot_status": snap["status"] if snap else None,
            "profile_id": op["profile_id"], "runtime_id": op["runtime_id"], "fencing_token": op["fencing_token"],
            "expected_base_rev": op["expected_base_rev"]}
