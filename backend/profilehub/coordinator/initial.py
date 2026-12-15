"""A new profile's identity and r0 (M2-4; ADR-004, A-02 round 2).

A profile is created in `maintenance` / pending `initial`, waiting for a
worker. The scheduler gives the identity job to a worker that has the
engine's runtime image; the worker generates the identity OFFLINE inside
that image (runtime/gen_identity.py) and submits it. The coordinator checks
that it is what was asked for (engine, pinned build, target OS, locale,
timezone, geolocation, device preset), stores it as exact canonical JSON, then commits the
typed empty r0 itself under the initial maintenance lease (it holds the keys
and the store). Only then is the profile Ready.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any
from uuid import UUID

import psycopg
from psycopg.types.json import Jsonb

from ..engines import devices
from ..engines.contract import Identity
from . import core, pipeline
from .client import DbCoordinator
from .identity import store_identity
from .placement import WORKER_FRESH_S
from .store import Quarantine

INITIAL_FORMAT = core.INITIAL_FORMAT
JOB_TIMEOUT_MIN = 10  # a job its worker never answered (worker died) is given to another
MAX_ATTEMPTS = 3  # then the profile shows identity_failed instead of retrying forever
RETRY_AFTER_S = 60

_JOBS_OF = "c.kind = 'identity' AND c.payload->>'profile_id' = p.id::text"


def expire_stale_jobs(conn: psycopg.Connection) -> int:
    return conn.execute(
        f"""UPDATE worker_command SET acked_at = now(), result = '{{"error": "timeout"}}'::jsonb
            WHERE kind = 'identity' AND acked_at IS NULL
              AND created_at < now() - interval '{JOB_TIMEOUT_MIN} minutes'""").rowcount


def mark_failed(conn: psycopg.Connection) -> int:
    return conn.execute(
        f"""UPDATE browser_profile p SET state_reason = 'identity_failed'
            WHERE p.lifecycle_state = 'maintenance' AND p.pending_operation = 'initial' AND p.deleted_at IS NULL
              AND p.current_identity_version IS NULL AND p.state_reason IS DISTINCT FROM 'identity_failed'
              AND (SELECT count(*) FROM worker_command c WHERE {_JOBS_OF} AND c.result ? 'error') >= {MAX_ATTEMPTS}""").rowcount


def waiting_profiles(conn: psycopg.Connection, limit: int = 50) -> list[dict[str, Any]]:
    """Waiting for an identity: no job in flight, not failed for good, not
    within the back-off after a failed attempt."""
    return conn.execute(
        f"""SELECT p.id, p.engine, p.engine_build_id, p.identity_request, p.home_worker_id FROM browser_profile p
            WHERE p.lifecycle_state = 'maintenance' AND p.pending_operation = 'initial' AND p.deleted_at IS NULL
              AND p.current_identity_version IS NULL AND p.state_reason IS DISTINCT FROM 'identity_failed'
              AND NOT EXISTS (SELECT 1 FROM worker_command c WHERE {_JOBS_OF} AND c.acked_at IS NULL)
              AND NOT EXISTS (SELECT 1 FROM worker_command c WHERE {_JOBS_OF} AND c.result ? 'error'
                              AND c.acked_at > now() - interval '{RETRY_AFTER_S} seconds')
            ORDER BY p.created_at LIMIT %s""", (limit,)).fetchall()


def identity_worker(conn: psycopg.Connection, engine: str, engine_build_id: str, allow_experimental: bool,
                    home_worker_id: str | None = None) -> str | None:
    """Any online, reconciled server worker with the engine image; no slot is
    used (a short offline job). A desktop profile's identity is made on its
    home machine only (ADR-006): the persona takes that machine's OS."""
    row = conn.execute(
        f"""SELECT w.id FROM worker w
            WHERE w.state = 'online' AND w.reconciled_at IS NOT NULL
              AND w.last_seen_at > now() - interval '{WORKER_FRESH_S} seconds' AND w.image_digests ? %(engine)s
              AND (%(exp)s OR EXISTS (SELECT 1 FROM engine_qualification q WHERE q.engine_build_id = %(build)s
                                        AND q.worker_class = w.worker_class AND q.readiness = 'qualified'))
              AND (CASE WHEN %(home)s::text IS NULL THEN w.owner_operator_id IS NULL ELSE w.id = %(home)s END)
            ORDER BY (SELECT count(*) FROM worker_command c WHERE c.worker_id = w.id AND c.acked_at IS NULL), w.id
            LIMIT 1""", {"engine": engine, "build": engine_build_id, "exp": allow_experimental,
                         "home": home_worker_id}).fetchone()
    return row["id"] if row else None


def dispatch_identity_jobs(conn: psycopg.Connection, *, allow_experimental: bool) -> int:
    expire_stale_jobs(conn)
    mark_failed(conn)
    n = 0
    for p in waiting_profiles(conn):
        worker_id = identity_worker(conn, p["engine"], p["engine_build_id"], allow_experimental, p["home_worker_id"])
        if worker_id is None:
            continue
        conn.execute("INSERT INTO worker_command (worker_id, kind, payload) VALUES (%s, 'identity', %s)",
                     (worker_id, Jsonb({"profile_id": str(p["id"]), "engine": p["engine"],
                                        "engine_build_id": p["engine_build_id"], "request": p["identity_request"]})))
        n += 1
    return n


def _browser_version(conn: psycopg.Connection, build_id: str) -> str:
    row = conn.execute("SELECT browser_version FROM engine_build WHERE id = %s", (build_id,)).fetchone()
    return (row or {}).get("browser_version") or ""


def _matches_request(identity: Identity, profile: dict[str, Any]) -> str | None:
    req = profile["identity_request"] or {}
    checks = {"engine": (identity.engine, profile["engine"]),
              "engine_build_id": (identity.engine_build_id, profile["engine_build_id"]),
              "target_os": (identity.target_os, req.get("target_os")), "locale": (identity.locale, req.get("locale")),
              "timezone": (identity.timezone, req.get("timezone"))}
    for name, (got, want) in checks.items():
        if got != want:
            return name
    geo = req.get("geolocation")
    if geo and (identity.geolocation is None or abs(identity.geolocation.latitude - geo["latitude"]) > 1e-6
                or abs(identity.geolocation.longitude - geo["longitude"]) > 1e-6):
        return "geolocation"
    persona = (identity.payload.get("_meta") or {}).get("library") if identity.engine == "shardx_chromium" else None
    if req.get("persona") and persona and persona != req["persona"]:
        return "persona"
    wrong = devices.mismatch(req.get("device"), identity)
    if wrong:
        return f"device.{wrong}"
    return None


def accept_identity(conn: psycopg.Connection, worker_id: str, profile_id: UUID, identity: dict[str, Any]) -> UUID:
    """The worker's generated identity: only from the worker the job was
    given to, only while the profile still waits for it, only if it is what
    was requested. Stores it and takes the initial maintenance lease; returns
    the initial operation (r0 is committed by commit_r0, outside this tx)."""
    job = conn.execute("""SELECT id FROM worker_command WHERE kind = 'identity' AND worker_id = %s AND acked_at IS NULL
                          AND payload->>'profile_id' = %s""", (worker_id, str(profile_id))).fetchone()
    profile = conn.execute("SELECT * FROM browser_profile WHERE id = %s AND deleted_at IS NULL FOR UPDATE",
                           (profile_id,)).fetchone()
    if profile is None or job is None:
        from .worker_ops import WorkerForbidden

        raise WorkerForbidden("job_not_found", "no identity job for this profile on this worker")
    try:
        ident = Identity.from_canonical(identity)
    except Exception as e:  # noqa: BLE001 - IdentityInvalid and friends
        raise core.CoordinatorError("identity_invalid", str(e)[:200]) from e
    wrong = _matches_request(ident, profile)
    if wrong:
        raise core.CoordinatorError("identity_mismatch", f"{wrong} differs from the request")
    if profile["current_identity_version"] is not None:
        current = conn.execute("SELECT checksum FROM identity_version WHERE profile_id = %s AND is_current",
                               (profile_id,)).fetchone()
        if current["checksum"] != ident.checksum:
            raise core.CoordinatorError("identity_exists", "the profile already has an identity")
    elif profile["lifecycle_state"] != "maintenance" or profile["pending_operation"] != "initial":
        raise core.CoordinatorError("not_waiting", f"profile is {profile['lifecycle_state']}")
    else:
        store_identity(conn, profile_id, 1, ident.canonical(), reason="create")
        # The persona seed is unique per workspace, so this hash cannot collide with
        # another profile's; the summary is what the list and the duplicate report use.
        from ..services import fingerprints

        fingerprints.publish(conn, profile_id, ident.canonical(), _browser_version(conn, profile["engine_build_id"]))
    op = conn.execute("""SELECT operation_id FROM checkpoint_operation WHERE profile_id = %s AND kind = 'initial'
                         AND state = 'pending'""", (profile_id,)).fetchone()
    if op is not None:
        return op["operation_id"]
    op_id, _ = core.begin_maintenance(conn, profile_id, "initial")
    return op_id


# Engines whose identity is a pure computation (no browser started): the control plane can make it
# at once, so a new profile is Ready when the create call returns (no wait for a worker job).
INLINE_IDENTITY_ENGINES = frozenset({"aliasmode_chromium", "aliasmode_firefox", "chromaphore_chromium", "shardx_chromium"})


def initialize_inline(tx: Any, store: Any, quarantine_dir: Path, master_key: bytes, profile_id: UUID) -> bool:
    """Generate the identity here and commit r0 now. False = left to the worker job (nothing changed)."""
    from ..engines import get_provider
    from ..engines.contract import Geolocation, IdentityRequest
    from ..engines.fingerprint_chromium import font_check_enabled
    from ..services import fingerprints

    if store is None:
        return False
    with tx() as c:
        profile = c.execute("SELECT * FROM browser_profile WHERE id = %s AND deleted_at IS NULL FOR UPDATE",
                            (profile_id,)).fetchone()
        if (profile is None or profile["current_identity_version"] is not None
                or profile["lifecycle_state"] != "maintenance" or profile["pending_operation"] != "initial"):
            return False
        req = profile["identity_request"] or {}
        eng = profile["engine"]
        if not (eng in INLINE_IDENTITY_ENGINES
                or (eng == "fingerprint_chromium" and not font_check_enabled(req.get("target_os", "")))):
            return False
        geo = req.get("geolocation")
        request = IdentityRequest(
            target_os=req["target_os"], locale=req["locale"], timezone=req["timezone"],
            geolocation=(Geolocation(geo["latitude"], geo["longitude"], geo.get("accuracy", 50.0)) if geo else None),
            seed=req.get("seed"), brand=req.get("brand"), device=req.get("device"), persona=req.get("persona"),
        )
        try:
            ident = get_provider(eng).generate_identity(request)
        except Exception:  # noqa: BLE001 - the worker job will try (and report) instead
            return False
        if _matches_request(ident, profile) is not None:
            return False
        store_identity(c, profile_id, 1, ident.canonical(), reason="create")
        fingerprints.publish(c, profile_id, ident.canonical(), _browser_version(c, profile["engine_build_id"]))
        op_id, _ = core.begin_maintenance(c, profile_id, "initial")
    commit_r0(tx, store, quarantine_dir, master_key, profile_id, op_id)
    return True


def commit_r0(tx: Any, store: Any, quarantine_dir: Path, master_key: bytes, profile_id: UUID,
              operation_id: UUID) -> core.CommitResult:
    """The typed empty r0, sealed and committed on the coordinator (idempotent per operation)."""
    with tx() as c:
        p = c.execute("SELECT workspace_id, engine, engine_build_id FROM browser_profile WHERE id = %s",
                      (profile_id,)).fetchone()
    result = pipeline.export_and_commit(DbCoordinator(tx), store, Quarantine(quarantine_dir), master_key=master_key,
                                        workspace_id=p["workspace_id"], profile_id=profile_id, operation_id=operation_id,
                                        plaintext=b"", fmt=INITIAL_FORMAT, engine=p["engine"],
                                        engine_build_id=p["engine_build_id"], identity_version=1)
    with tx() as c:
        c.execute("UPDATE browser_profile SET state_reason = NULL WHERE id = %s AND lifecycle_state = 'ready'",
                  (profile_id,))
    return result


def finish_pending_r0(tx: Any, store: Any, quarantine_dir: Path, master_key: bytes) -> int:
    """Scheduler: an identity was stored but r0 did not commit (crash, store
    down). While the initial maintenance lease lives, the same operation is
    retried (idempotent). After it lapsed, the operation continues as a
    fenced recovery attempt of the SAME operation, from the sealed copy the
    coordinator quarantined (core.begin_maintenance; never a fresh initial)."""
    with tx() as c:
        rows = c.execute("""SELECT o.profile_id, o.operation_id, p.workspace_id,
                                   l.operation_id AS lease_op, l.lease_kind,
                                   (l.profile_id IS NOT NULL AND l.state <> 'expired' AND l.expires_at > now()) AS live
                            FROM checkpoint_operation o JOIN browser_profile p ON p.id = o.profile_id
                            LEFT JOIN profile_lease l ON l.profile_id = o.profile_id
                            WHERE o.kind = 'initial' AND o.state = 'pending' AND p.current_identity_version IS NOT NULL
                              AND o.created_at < now() - interval '30 seconds'""").fetchall()
    done = 0
    q = Quarantine(quarantine_dir)
    for r in rows:
        try:
            if r["live"] and r["lease_op"] == r["operation_id"]:
                commit_r0(tx, store, quarantine_dir, master_key, r["profile_id"], r["operation_id"])
                done += 1
                continue
            manifest = q.get(r["operation_id"])
            if manifest is None:
                continue  # nothing sealed here: an admin decides (no fresh initial behind the fencing)
            if r["live"]:
                with tx() as c:
                    src = c.execute("SELECT source_operation_id FROM checkpoint_operation WHERE operation_id = %s",
                                    (r["lease_op"],)).fetchone() if r["lease_op"] else None
                if r["lease_kind"] != "maintenance" or src is None or src["source_operation_id"] != r["operation_id"]:
                    continue  # the profile is held by something else
                attempt = r["lease_op"]  # a recovery attempt of this operation already holds the lease
            else:
                with tx() as c:
                    attempt, _ = core.begin_maintenance(c, r["profile_id"], "recovery",
                                                        source_operation_id=r["operation_id"])
            pipeline.finish(DbCoordinator(tx), store, q, manifest, workspace_id=r["workspace_id"],
                            commit_operation_id=attempt)
            with tx() as c:
                c.execute("UPDATE browser_profile SET state_reason = NULL WHERE id = %s AND lifecycle_state = 'ready'",
                          (r["profile_id"],))
            done += 1
        except Exception:  # noqa: BLE001 - next tick retries
            continue
    return done
