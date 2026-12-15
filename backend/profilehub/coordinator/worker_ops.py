"""Coordinator side of the worker channel (ADR-005).

Every function takes the AUTHENTICATED worker id (derived from its token,
never from the request) and refuses anything that is not that worker's: its
runtimes, its operations, the objects of profiles it currently holds. The
data-key functions need the master key; it never leaves the coordinator.
"""

from __future__ import annotations

import base64
import hashlib
import secrets
import time
from typing import Any
from uuid import UUID, uuid4

import psycopg
from psycopg.types.json import Jsonb

from ..security import envelope
from . import core
from .identity import load_identity
from .store import ObjectStore, object_key, snapshot_aad

KEY_VERSION = 1
PRESIGN_TTL_S = 900


class WorkerForbidden(core.CoordinatorError):
    """The thing exists (or not) but is not this worker's: callers answer 404."""


def _sha(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


# --- credentials ---------------------------------------------------------------------


def create_credential(conn: psycopg.Connection, worker_id: str, created_by: UUID | None = None,
                      owner_operator_id: UUID | None = None) -> str:
    """A new token for `worker_id`. Returned once; only its SHA-256 is stored.
    `owner_operator_id`: a desktop agent's person (ADR-006); None for a Linux worker."""
    token = "phw_" + base64.urlsafe_b64encode(secrets.token_bytes(32)).decode().rstrip("=")
    conn.execute("INSERT INTO worker_credential (worker_id, token_sha256, created_by, owner_operator_id) "
                 "VALUES (%s, %s, %s, %s)", (worker_id, _sha(token), created_by, owner_operator_id))
    return token


def revoke_credentials(conn: psycopg.Connection, worker_id: str) -> int:
    return conn.execute("UPDATE worker_credential SET revoked_at = now() WHERE worker_id = %s AND revoked_at IS NULL",
                        (worker_id,)).rowcount


def authenticate(conn: psycopg.Connection, token: str | None) -> str | None:
    if not token or not token.startswith("phw_") or len(token) > 100:
        return None
    row = conn.execute("SELECT worker_id FROM worker_credential WHERE token_sha256 = %s AND revoked_at IS NULL",
                       (_sha(token),)).fetchone()
    return row["worker_id"] if row else None


# --- ownership -----------------------------------------------------------------------


def runtime_of(conn: psycopg.Connection, worker_id: str, runtime_id: UUID) -> dict[str, Any]:
    rt = conn.execute("SELECT * FROM runtime WHERE id = %s", (runtime_id,)).fetchone()
    if rt is None or rt["worker_id"] != worker_id:
        raise WorkerForbidden("runtime_not_found", "no such runtime on this worker")
    return rt


def operation_of(conn: psycopg.Connection, worker_id: str, operation_id: UUID) -> dict[str, Any]:
    """Data operations of this worker's runtimes. Maintenance operations run by
    a worker (initial identity, M2-4) get their own binding later."""
    op = conn.execute("SELECT * FROM checkpoint_operation WHERE operation_id = %s", (operation_id,)).fetchone()
    if op is None or op["runtime_id"] is None:
        raise WorkerForbidden("operation_not_found", "no such operation on this worker")
    runtime_of(conn, worker_id, op["runtime_id"])
    return op


def _artifact_row(conn: psycopg.Connection, operation_id: UUID) -> dict[str, Any] | None:
    return conn.execute("SELECT * FROM operation_artifact WHERE operation_id = %s", (operation_id,)).fetchone()


# --- artifacts and data keys ---------------------------------------------------------


def issue_artifact(conn: psycopg.Connection, master_key: bytes, worker_id: str, operation_id: UUID) -> dict[str, Any]:
    """The snapshot id, object key and data key for one data operation. Issued
    once and immutable; a retry gets the same artifact (the quarantined copy
    of a crashed attempt stays valid)."""
    op = operation_of(conn, worker_id, operation_id)
    if op["state"] != "pending":
        raise core.CoordinatorError("operation_finished", f"operation is {op['state']}")
    profile = conn.execute("SELECT workspace_id, current_identity_version FROM browser_profile WHERE id = %s",
                           (op["profile_id"],)).fetchone()
    row = _artifact_row(conn, operation_id)
    if row is None:
        sid = uuid4()
        dek = envelope.new_dek()
        iv = profile["current_identity_version"]
        dek_nonce, wrapped = envelope.wrap_dek(master_key, dek, snapshot_aad(str(profile["workspace_id"]),
                                                                             str(op["profile_id"]), str(sid), iv))
        env = {"envelope_version": envelope.ENVELOPE_VERSION, "key_version": KEY_VERSION,
               "wrapped_dek": wrapped.hex(), "dek_nonce": dek_nonce.hex(), "identity_version": iv}
        conn.execute("""INSERT INTO operation_artifact (operation_id, snapshot_id, object_key, envelope, worker_id)
                        VALUES (%s, %s, %s, %s, %s) ON CONFLICT (operation_id) DO NOTHING""",
                     (operation_id, sid, object_key(profile["workspace_id"], op["profile_id"], sid), Jsonb(env),
                      worker_id))
        row = _artifact_row(conn, operation_id)
    if row["worker_id"] != worker_id:
        raise WorkerForbidden("operation_not_found", "artifact belongs to another worker")
    env = row["envelope"]
    dek = envelope.unwrap_dek(master_key, bytes.fromhex(env["dek_nonce"]), bytes.fromhex(env["wrapped_dek"]),
                              snapshot_aad(str(profile["workspace_id"]), str(op["profile_id"]), str(row["snapshot_id"]),
                                           env["identity_version"]))
    return {"operation_id": operation_id, "snapshot_id": row["snapshot_id"], "object_key": row["object_key"],
            "envelope": env, "dek": dek, "workspace_id": profile["workspace_id"], "profile_id": op["profile_id"]}


def register_snapshot(conn: psycopg.Connection, worker_id: str, operation_id: UUID, snapshot_id: UUID, *,
                      object_key_: str | None, envelope_: dict[str, Any], **fields: Any) -> dict:
    """core.register_snapshot, bound to the artifact this worker was issued:
    same snapshot id, same object key, the coordinator's own key wrap."""
    operation_of(conn, worker_id, operation_id)
    art = _artifact_row(conn, operation_id)
    if art is None:
        raise core.CoordinatorError("artifact_required", "request the operation's artifact first")
    if art["snapshot_id"] != snapshot_id or object_key_ not in (None, art["object_key"]):
        raise core.CoordinatorError("artifact_mismatch", "snapshot id or object key differs from the issued artifact")
    issued = art["envelope"]
    if any(envelope_.get(k) != v for k, v in issued.items()) or not envelope_.get("nonce"):
        raise core.CoordinatorError("artifact_mismatch", "envelope is not the issued data key")
    return core.register_snapshot(conn, operation_id, snapshot_id, object_key=object_key_, envelope=envelope_, **fields)


def presign(conn: psycopg.Connection, store: Any, worker_id: str, key: str, *, base_url: str | None = None) -> dict[str, dict]:
    """URLs for one key: create/verify the object of this worker's pending
    operation, or read a stored snapshot of a profile this worker holds a
    live runtime for. Never DELETE; nothing else."""
    art = conn.execute("""SELECT a.worker_id, o.state, o.runtime_id FROM operation_artifact a
                          JOIN checkpoint_operation o ON o.operation_id = a.operation_id WHERE a.object_key = %s""",
                       (key,)).fetchone()
    if art is not None and art["worker_id"] == worker_id:
        runtime_of(conn, worker_id, art["runtime_id"])
        methods = ("head", "put", "get") if art["state"] == "pending" else ("head", "get")
        if base_url is not None and hasattr(store, "tg"):
            return {m: store.presign(m, key, PRESIGN_TTL_S, base_url=base_url) for m in methods}
        return {m: store.presign(m, key, PRESIGN_TTL_S) for m in methods}
    held = conn.execute("""SELECT 1 FROM session_snapshot s JOIN runtime r ON r.profile_id = s.profile_id
                           WHERE s.object_key = %s AND s.status IN ('uploaded', 'committed')
                             AND r.worker_id = %s AND r.stop_confirmed_at IS NULL""", (key, worker_id)).fetchone()
    if held is None:
        raise WorkerForbidden("object_forbidden", "this worker has no access to that object")
    if base_url is not None and hasattr(store, "tg"):
        return {m: store.presign(m, key, PRESIGN_TTL_S, base_url=base_url) for m in ("head", "get")}
    return {m: store.presign(m, key, PRESIGN_TTL_S) for m in ("head", "get")}


def restore_material(conn: psycopg.Connection, master_key: bytes, worker_id: str, runtime_id: UUID) -> dict[str, Any]:
    """What a worker needs to restore the head of the profile of ITS runtime:
    the plan (agent/restore.py) and the data key of each snapshot in it.
    Only while the runtime holds the profile's lease."""
    from ..agent.restore import RestoreRefused, plan_restore

    rt = runtime_of(conn, worker_id, runtime_id)
    lease = conn.execute("SELECT * FROM profile_lease WHERE profile_id = %s", (rt["profile_id"],)).fetchone()
    if rt["stop_confirmed_at"] is not None or lease is None or lease["runtime_id"] != runtime_id \
            or lease["state"] not in ("starting", "active"):
        raise core.CoordinatorError("no_lease", "the runtime does not hold the profile")
    try:
        plan = plan_restore(conn, rt["profile_id"])
    except RestoreRefused as e:
        raise core.CoordinatorError("restore_refused", str(e)) from e
    ws = conn.execute("SELECT workspace_id FROM browser_profile WHERE id = %s", (rt["profile_id"],)).fetchone()["workspace_id"]
    keys = {}
    for snap in filter(None, (plan.full, plan.overlay)):
        env = snap["envelope"]
        keys[str(snap["snapshot_id"])] = envelope.unwrap_dek(
            master_key, bytes.fromhex(env["dek_nonce"]), bytes.fromhex(env["wrapped_dek"]),
            snapshot_aad(str(ws), str(rt["profile_id"]), str(snap["snapshot_id"]), env["identity_version"]))
    return {"workspace_id": ws, "plan": plan, "keys": keys}


def launch_material(conn: psycopg.Connection, master_key: bytes, worker_id: str, runtime_id: UUID) -> dict[str, Any]:
    """Everything the worker needs to launch ITS runtime, sent once over the
    authenticated channel while the runtime holds the lease: the current
    identity (canonical), the profile's own proxy with its credential, the
    proxy's pinned exit (for the preflight expectation) and the restore
    material. Never for another worker, never after the stop proof."""
    from ..services.common import read_secret

    restore = restore_material(conn, master_key, worker_id, runtime_id)
    rt = runtime_of(conn, worker_id, runtime_id)
    p = conn.execute("""SELECT p.id, p.engine, p.engine_build_id, p.proxy_id, p.allow_direct_egress,
                        p.start_urls, p.identity_request, b.snapshot_format
                        FROM browser_profile p JOIN engine_build b ON b.id = p.engine_build_id
                        WHERE p.id = %s""", (rt["profile_id"],)).fetchone()
    identity, checksum, version = load_identity(conn, rt["profile_id"])
    req = p["identity_request"] or {}
    req_tz = req.get("timezone")
    req_locale = req.get("locale")
    location_override = (
        {"timezone": req_tz, "locale": req_locale}
        if (req_tz and req_tz != identity.get("timezone")) or (req_locale and req_locale != identity.get("locale"))
        else None
    )
    proxy = None
    if p["proxy_id"] is not None:
        x = conn.execute("SELECT * FROM proxy WHERE id = %s AND deleted_at IS NULL", (p["proxy_id"],)).fetchone()
        if x is None:
            raise core.CoordinatorError("proxy_missing", "the profile's proxy was deleted")
        proxy = {"scheme": x["protocol"], "host": x["host"], "port": x["port"], "username": x["username"],
                 "password": read_secret(conn, x["password_secret_id"], "proxy_password", master_key)
                 if x["password_secret_id"] else None,
                 "expected_ip": str(x["expected_ip"]) if x["expected_ip"] else None}
    if proxy is None and not p["allow_direct_egress"]:
        raise core.CoordinatorError("proxy_required", "a managed launch never goes straight to the network "
                                                     "unless the profile allows direct egress")
    from ..services.cookies import pending_for_launch

    return {"runtime_id": runtime_id, "profile_id": rt["profile_id"], "fencing_token": rt["fencing_token"],
            "engine": p["engine"], "engine_build_id": p["engine_build_id"], "snapshot_format": p["snapshot_format"],
            "identity": identity, "identity_checksum": checksum, "identity_version": version,
            "location_override": location_override,
            "proxy": proxy, "restore": restore, "start_urls": list(p["start_urls"] or []),
            # Cookies imported from a file (D3): applied when this runtime reaches running (core.activate).
            "cookie_import": pending_for_launch(conn, rt["profile_id"], runtime_id, master_key)}


# --- commands (long-poll) ------------------------------------------------------------


def touch(conn: psycopg.Connection, worker_id: str) -> None:
    conn.execute("UPDATE worker SET last_seen_at = now() WHERE id = %s", (worker_id,))


REDELIVER_AFTER_S = 120  # an unacknowledged command is offered again after this (worker restart, lost ack)


def pending_commands(conn: psycopg.Connection, worker_id: str, limit: int = 100) -> list[dict[str, Any]]:
    """Commands not yet delivered, or delivered long ago and never acknowledged.
    A command being handled right now is not offered again on every poll."""
    rows = conn.execute(
        f"""SELECT id, kind, runtime_id, payload, created_at FROM worker_command
            WHERE worker_id = %s AND acked_at IS NULL
              AND (delivered_at IS NULL OR delivered_at < now() - interval '{REDELIVER_AFTER_S} seconds')
            ORDER BY created_at LIMIT %s FOR UPDATE SKIP LOCKED""", (worker_id, limit)).fetchall()
    if rows:
        conn.execute("UPDATE worker_command SET delivered_at = now() WHERE id = ANY(%s)", ([r["id"] for r in rows],))
    return rows


def ack_command(conn: psycopg.Connection, worker_id: str, command_id: UUID, result: dict[str, Any]) -> None:
    n = conn.execute("""UPDATE worker_command SET acked_at = coalesce(acked_at, now()), result = coalesce(result, %s)
                        WHERE id = %s AND worker_id = %s""", (Jsonb(result), command_id, worker_id)).rowcount
    if n == 0:
        raise WorkerForbidden("command_not_found", "no such command for this worker")


def fetch_commands(tx: Any, worker_id: str) -> list[dict[str, Any]]:
    """One round of the long-poll, in its own short transaction (also the heartbeat)."""
    with tx() as c:
        touch(c, worker_id)
        return pending_commands(c, worker_id)


def wait_for_commands(tx: Any, worker_id: str, wait_s: float, step_s: float = 0.5) -> list[dict[str, Any]]:
    """Long-poll: short transactions, never one held open while waiting."""
    end = time.monotonic() + max(0.0, min(wait_s, 25.0))
    while True:
        rows = fetch_commands(tx, worker_id)
        if rows or time.monotonic() >= end:
            return rows
        time.sleep(step_s)
