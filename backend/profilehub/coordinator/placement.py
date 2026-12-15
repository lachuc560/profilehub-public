"""Placement, quota and the open queue (M2-2; IMPLEMENTATION_PLAN §1, CLOUD_SYNC_DESIGN §5.3).

Open = a request. It is placed at once when a compatible worker has a free
slot, otherwise it waits ("Đang chờ slot") and the scheduler tick places it
later, oldest first. Placing = core.acquire_runtime (the reviewed lease and
fencing rules) on the chosen worker + a `start` command for that worker.
Close = a `stop` command for the worker that runs it; the data verdict still
comes only from the stop proof (core.confirm_stop).

Compatible worker: online (polled within WORKER_FRESH_S), reconciled, has the
engine's runtime image, a free slot (capacity_slots minus runtimes without a
stop proof), and the build is qualified on its worker class, or experimental
builds are allowed (DEV).
"""

from __future__ import annotations

import dataclasses
from typing import Any
from uuid import UUID

import psycopg
from psycopg.types.json import Jsonb

from . import core
from .client import to_json

WORKER_FRESH_S = 45


class PlacementError(core.CoordinatorError):
    pass


def _profile_for_update(conn: psycopg.Connection, profile_id: UUID) -> dict[str, Any]:
    p = conn.execute("""SELECT id, workspace_id, engine, engine_build_id, lifecycle_state, proxy_id, deleted_at,
                               identity_request, runtime_mode, home_worker_id, target_os, roaming, created_by,
                               assignee_id, allow_host_drift
                        FROM browser_profile WHERE id = %s FOR UPDATE""", (profile_id,)).fetchone()
    if p is None or p["deleted_at"] is not None:
        raise PlacementError("profile_not_found")
    return p


def live_runtime(conn: psycopg.Connection, profile_id: UUID) -> dict[str, Any] | None:
    return conn.execute("""SELECT r.*, o.name AS requested_by_name FROM runtime r
                           LEFT JOIN operator o ON o.id = r.requested_by
                           WHERE r.profile_id = %s AND r.stop_confirmed_at IS NULL""", (profile_id,)).fetchone()


def queued_request(conn: psycopg.Connection, profile_id: UUID) -> dict[str, Any] | None:
    return conn.execute("SELECT * FROM runtime_request WHERE profile_id = %s AND state = 'queued'",
                        (profile_id,)).fetchone()


def quota(conn: psycopg.Connection, operator_id: UUID) -> dict[str, int]:
    row = conn.execute(
        """SELECT o.max_runtimes,
                  (SELECT count(*) FROM runtime r WHERE r.requested_by = o.id AND r.stop_confirmed_at IS NULL) AS live,
                  (SELECT count(*) FROM runtime_request q WHERE q.operator_id = o.id AND q.state = 'queued') AS queued
           FROM operator o WHERE o.id = %s""", (operator_id,)).fetchone()
    return {"limit": row["max_runtimes"], "used": row["live"] + row["queued"], "live": row["live"], "queued": row["queued"]}


def free_slots(conn: psycopg.Connection) -> int:
    row = conn.execute(
        f"""SELECT coalesce(sum(greatest(w.capacity_slots - (SELECT count(*) FROM runtime r
                                 WHERE r.worker_id = w.id AND r.stop_confirmed_at IS NULL), 0)), 0) AS free
            FROM worker w WHERE w.state = 'online' AND w.reconciled_at IS NOT NULL
              AND w.last_seen_at > now() - interval '{WORKER_FRESH_S} seconds'""").fetchone()
    return int(row["free"])


def device_cores(profile: dict[str, Any]) -> int:
    """The CPU cores the profile's device preset asks for (0 = none recorded)."""
    device = (profile.get("identity_request") or {}).get("device") or {}
    return int(device.get("cores") or 0)


def max_cpu_count(conn: psycopg.Connection, engine: str) -> int | None:
    """The most CPUs any online worker with this engine's image has (None:
    no such worker, or none reported): the largest core count a new profile
    can be given and still be placed."""
    row = conn.execute(f"""SELECT max(cpu_count) AS n, bool_or(cpu_count IS NULL) AS unknown FROM worker
                           WHERE state = 'online' AND reconciled_at IS NOT NULL AND image_digests ? %s
                             AND last_seen_at > now() - interval '{WORKER_FRESH_S} seconds'""", (engine,)).fetchone()
    return None if row["unknown"] or row["n"] is None else int(row["n"])


def workers_online(conn: psycopg.Connection) -> int:
    return conn.execute(f"""SELECT count(*) AS n FROM worker WHERE state = 'online' AND reconciled_at IS NOT NULL
                            AND last_seen_at > now() - interval '{WORKER_FRESH_S} seconds'""").fetchone()["n"]


def choose_worker(conn: psycopg.Connection, engine: str, engine_build_id: str, allow_experimental: bool,
                  min_cores: int = 0, home_worker_id: str | None = None,
                  roaming_for: tuple[str, str] | None = None, lock_os: str | None = None) -> str | None:
    """The compatible worker with the most free slots, locked so two
    placements cannot both take its last slot. `min_cores`: the identity's
    core count, which the runtime is pinned to (a worker that never reported
    its CPUs is not excluded). Server profiles go to the server pool only; a
    desktop profile only to its home machine (ADR-006), whose CPUs are the
    person's own. `lock_os` (host lock, migration 0020): only a worker with
    that host OS is a candidate, whichever of the three routes picks it, so
    the check can never pass on one machine and the launch land on another."""
    candidates = conn.execute(
        f"""SELECT w.id FROM worker w
            WHERE w.state = 'online' AND w.reconciled_at IS NOT NULL
              AND w.last_seen_at > now() - interval '{WORKER_FRESH_S} seconds'
              AND w.image_digests ? %(engine)s
              AND (%(exp)s OR EXISTS (SELECT 1 FROM engine_qualification q WHERE q.engine_build_id = %(build)s
                                        AND q.worker_class = w.worker_class AND q.readiness = 'qualified'))
              AND (%(lock_os)s::text IS NULL OR w.host_os = %(lock_os)s)
              AND (CASE WHEN %(owner)s::uuid IS NOT NULL
                        THEN w.owner_operator_id = %(owner)s::uuid AND w.host_os = %(os)s
                        WHEN %(home)s::text IS NULL
                        THEN w.owner_operator_id IS NULL AND (w.cpu_count IS NULL OR w.cpu_count >= %(cores)s)
                        ELSE w.id = %(home)s END)
            ORDER BY w.capacity_slots - (SELECT count(*) FROM runtime r
                                         WHERE r.worker_id = w.id AND r.stop_confirmed_at IS NULL) DESC, w.id""",
        {"engine": engine, "build": engine_build_id, "exp": allow_experimental, "cores": min_cores,
         "home": home_worker_id,
         # roaming_for=(operator, host_os): the profile follows the person between machines
         "owner": roaming_for[0] if roaming_for else None,
         "os": roaming_for[1] if roaming_for else None, "lock_os": lock_os}).fetchall()
    for c in candidates:
        w = conn.execute("SELECT id, capacity_slots FROM worker WHERE id = %s FOR UPDATE", (c["id"],)).fetchone()
        used = conn.execute("SELECT count(*) AS n FROM runtime WHERE worker_id = %s AND stop_confirmed_at IS NULL",
                            (w["id"],)).fetchone()["n"]
        if used < w["capacity_slots"]:
            return w["id"]
    return None


def host_lock_os(profile: dict[str, Any]) -> str | None:
    """The host OS a profile is locked to (migration 0020), or None. A ShardX
    persona is one machine and the engine build differs per platform, so it
    runs only on a worker of the persona's OS unless `allow_host_drift` is set."""
    if profile["engine"] == "shardx_chromium" and not profile.get("allow_host_drift"):
        return profile["target_os"]
    return None


def _roams(profile: dict[str, Any]) -> bool:
    return profile["runtime_mode"] == "desktop" and bool(profile.get("roaming"))


def _has_own_online_worker(conn: psycopg.Connection, operator_id: UUID, host_os: str, engine: str) -> bool:
    """True if this operator has an online, reconciled desktop worker on their own PC."""
    os_clause = "" if engine.startswith("aliasmode_") else "AND w.host_os = %(os)s"
    row = conn.execute(
        f"""SELECT 1 FROM worker w
            WHERE w.owner_operator_id = %(owner)s
              {os_clause}
              AND w.state = 'online'
              AND w.reconciled_at IS NOT NULL
              AND w.last_seen_at > now() - interval '{WORKER_FRESH_S} seconds'
              AND w.image_digests ? %(engine)s
            LIMIT 1""",
        {"owner": str(operator_id), "os": host_os, "engine": engine},
    ).fetchone()
    return row is not None


def _place(conn: psycopg.Connection, req: dict[str, Any], profile: dict[str, Any], allow_experimental: bool,
           preferred_worker_id: str | None = None) -> bool:
    # If this desktop profile's home_worker_id belongs to someone else (e.g. a shared
    # workspace machine), prefer the caller's own online desktop worker first; if the
    # home_worker_id already belongs to the caller, honour that pinned machine first.
    lock_os = host_lock_os(profile)
    cores = device_cores(profile)
    worker_id: str | None = None
    if preferred_worker_id is not None:
        # The person opened it from this very machine (validated in request_open): run it here.
        worker_id = preferred_worker_id
    elif profile["runtime_mode"] == "desktop" and not _roams(profile):
        home_wid = profile.get("home_worker_id")
        home_row = (
            conn.execute("SELECT owner_operator_id FROM worker WHERE id = %s", (home_wid,)).fetchone()
            if home_wid
            else None
        )
        if home_row is not None and home_row["owner_operator_id"] == req["operator_id"]:
            worker_id = choose_worker(
                conn,
                profile["engine"],
                profile["engine_build_id"],
                allow_experimental,
                cores,
                home_wid,
                roaming_for=None,
                lock_os=lock_os,
            )
        else:
            worker_id = choose_worker(
                conn,
                profile["engine"],
                profile["engine_build_id"],
                allow_experimental,
                cores,
                None,
                roaming_for=(str(req["operator_id"]), profile["target_os"]),
                lock_os=lock_os,
            )
    else:
        worker_id = choose_worker(
            conn,
            profile["engine"],
            profile["engine_build_id"],
            allow_experimental,
            cores,
            None if _roams(profile) else profile.get("home_worker_id"),
            roaming_for=(str(req["operator_id"]), profile["target_os"]) if _roams(profile) else None,
            lock_os=lock_os,
        )
    if worker_id is None:
        return False
    try:
        grant = core.acquire_runtime(conn, req["profile_id"], worker_id)
    except core.CoordinatorError as e:
        conn.execute("UPDATE runtime_request SET state = 'failed', reason = %s, finished_at = now() WHERE id = %s",
                     (e.code, req["id"]))
        return False
    conn.execute("UPDATE runtime SET requested_by = %s WHERE id = %s", (req["operator_id"], grant.runtime_id))
    payload = {**to_json(dataclasses.asdict(grant)), "engine": profile["engine"],
               "engine_build_id": profile["engine_build_id"]}
    conn.execute("INSERT INTO worker_command (worker_id, kind, runtime_id, payload) VALUES (%s, 'start', %s, %s)",
                 (worker_id, grant.runtime_id, Jsonb(payload)))
    conn.execute("""UPDATE runtime_request SET state = 'placed', runtime_id = %s, worker_id = %s, finished_at = now()
                    WHERE id = %s""", (grant.runtime_id, worker_id, req["id"]))
    return True


def _check_preferred_worker(conn: psycopg.Connection, profile: dict[str, Any], operator_id: UUID, is_admin: bool,
                            worker_id: str, allow_experimental: bool) -> None:
    """The machine the person opens from: theirs (or any, for an admin), online, with the engine, a free slot.
    Never silently moves the open to another machine."""
    w = conn.execute(
        f"""SELECT w.id, w.host_os, w.owner_operator_id, w.worker_class, w.capacity_slots, w.image_digests,
                   o.workspace_id AS owner_ws,
                   (w.state = 'online' AND w.reconciled_at IS NOT NULL
                    AND w.last_seen_at > now() - interval '{WORKER_FRESH_S} seconds') AS online
            FROM worker w LEFT JOIN operator o ON o.id = w.owner_operator_id
            WHERE w.id = %s FOR UPDATE OF w""", (worker_id,)).fetchone()
    if w is None:
        raise PlacementError("preferred_worker_offline", "this machine is offline or not registered")
    if (w["owner_operator_id"] is None or w["owner_ws"] != profile["workspace_id"]
            or (w["owner_operator_id"] != operator_id and not is_admin)):
        raise PlacementError("preferred_worker_forbidden", "this machine is not yours")
    if not w["online"]:
        raise PlacementError("preferred_worker_offline", "this machine is not connected")
    has_engine = profile["engine"] in (w["image_digests"] or {})
    if has_engine and not allow_experimental:
        has_engine = conn.execute(
            """SELECT 1 FROM engine_qualification q WHERE q.engine_build_id = %s AND q.worker_class = %s
               AND q.readiness = 'qualified'""", (profile["engine_build_id"], w["worker_class"])).fetchone() is not None
    if not has_engine:
        raise PlacementError("preferred_worker_missing_engine", "this machine has no such engine")
    lock_os = host_lock_os(profile)
    if lock_os is not None and w["host_os"] != lock_os:
        raise PlacementError("host_mismatch", f"profile is {lock_os}, machine is {w['host_os']}")
    if profile["engine"] != "shardx_chromium" and not str(profile["engine"]).startswith("aliasmode_") and w["host_os"] != profile["target_os"]:
        # fonts, scrollbars and screen are the machine's own: the persona must be this machine's OS
        raise PlacementError("host_mismatch", f"profile is {profile['target_os']}, machine is {w['host_os']}")
    used = conn.execute("SELECT count(*) AS n FROM runtime WHERE worker_id = %s AND stop_confirmed_at IS NULL",
                        (worker_id,)).fetchone()["n"]
    if used >= w["capacity_slots"]:
        raise PlacementError("preferred_worker_busy", "this machine has no free slot")


def request_open(conn: psycopg.Connection, profile_id: UUID, operator_id: UUID, *,
                 allow_experimental: bool, preferred_worker_id: str | None = None,
                 is_admin: bool = False) -> dict[str, Any]:
    """Queue an open for this operator and place it now if a slot is free.
    Idempotent for the same operator while it waits."""
    profile = _profile_for_update(conn, profile_id)
    if profile["engine"] == "camoufox":
        preferred_worker_id = None  # scraping engine: server pool only
    live = live_runtime(conn, profile_id)
    if live is not None:
        raise PlacementError("already_open", "profile already has a runtime")
    req = queued_request(conn, profile_id)
    if req is not None:
        if req["operator_id"] != operator_id:
            raise PlacementError("queued_by_other", "another person is waiting to open this profile")
        return status(conn, profile_id)
    if profile["lifecycle_state"] != "ready":
        raise PlacementError("not_ready", f"profile is {profile['lifecycle_state']}")
    if preferred_worker_id is not None:
        _check_preferred_worker(conn, profile, operator_id, is_admin, preferred_worker_id, allow_experimental)
    elif profile["runtime_mode"] == "desktop" and not profile.get("roaming"):
        # (including an admin-shared workspace machine for staff self-created profiles).
        has_own = _has_own_online_worker(conn, operator_id, profile["target_os"], profile["engine"])
        if not has_own:
            home = conn.execute("""SELECT w.owner_operator_id, o.name, o.role FROM worker w LEFT JOIN operator o
                                   ON o.id = w.owner_operator_id WHERE w.id = %s""", (profile["home_worker_id"],)).fetchone()
            allowed_home = home is not None and home["owner_operator_id"] == operator_id
            if not allowed_home:
                raise PlacementError("not_home_machine", "this profile opens only on its own machine"
                                     + (f" ({home['name']}'s)" if home and home["name"] else ""))
    lock_os = host_lock_os(profile)
    if preferred_worker_id is None and lock_os is not None and not _roams(profile):
        # Say why at once instead of queueing for a machine that can never take it.
        # The same rule binds the chosen worker in choose_worker; this is only the
        # early, readable refusal. (Roaming has its own check below, by OS too.)
        if profile["runtime_mode"] == "desktop":
            fits = conn.execute("SELECT 1 FROM worker WHERE id = %s AND host_os = %s",
                                (profile["home_worker_id"], lock_os)).fetchone()
        else:
            fits = conn.execute("""SELECT 1 FROM worker WHERE owner_operator_id IS NULL AND host_os = %s
                                   AND image_digests ? %s LIMIT 1""", (lock_os, profile["engine"])).fetchone()
        if fits is None:
            raise PlacementError(
                "host_mismatch",
                f"profile này là máy {lock_os} và chỉ mở trên agent {lock_os}: "
                "mở trên hệ điều hành khác sẽ đổi phiên bản trình duyệt giữa hai lần đăng nhập")
    if preferred_worker_id is None and _roams(profile):
        # Roaming: any of this person's machines with the profile's OS (or any OS for Aliasmode),
        # and the same identity seed restores, so the platform keeps seeing one device.
        os_clause = "" if str(profile["engine"]).startswith("aliasmode_") else "AND w.host_os = %(os)s"
        here = conn.execute(f"""SELECT 1 FROM worker w WHERE w.owner_operator_id = %(owner)s
                                {os_clause} AND w.state = 'online' AND w.reconciled_at IS NOT NULL
                                AND w.last_seen_at > now() - interval '{WORKER_FRESH_S} seconds'
                                AND w.image_digests ? %(engine)s LIMIT 1""",
                            {"owner": str(operator_id), "os": profile["target_os"],
                             "engine": profile["engine"]}).fetchone()
        if here is None:
            raise PlacementError("no_roaming_machine",
                                 "chưa có máy nào của bạn đang chạy agent cho hệ điều hành này")
    # Serialize this operator's opens: two at once must not both fit in the last quota slot.
    conn.execute("SELECT 1 FROM operator WHERE id = %s FOR UPDATE", (operator_id,))
    q = quota(conn, operator_id)
    if q["used"] >= q["limit"]:
        raise PlacementError("quota_exceeded", f"{q['used']}/{q['limit']} runtimes in use")
    req = conn.execute("""INSERT INTO runtime_request (workspace_id, profile_id, operator_id) VALUES (%s, %s, %s)
                          RETURNING *""", (profile["workspace_id"], profile_id, operator_id)).fetchone()
    if preferred_worker_id is not None or _first_in_line(conn, req):
        _place(conn, req, profile, allow_experimental, preferred_worker_id)  # no free slot: it waits; the tick places it in order
    return status(conn, profile_id)


def _first_in_line(conn: psycopg.Connection, req: dict[str, Any]) -> bool:
    """Fairness: an open does not jump the queue of older requests for the same
    engine on the server pool. A desktop profile has its own machine: no queue
    to jump."""
    older = conn.execute("""SELECT 1 FROM runtime_request q JOIN browser_profile p ON p.id = q.profile_id
                            WHERE q.state = 'queued' AND q.created_at < %s AND p.runtime_mode = 'server'
                              AND (p.engine, 'server') = (SELECT engine, runtime_mode FROM browser_profile WHERE id = %s)
                            LIMIT 1""",
                         (req["created_at"], req["profile_id"])).fetchone()
    return older is None


def place_queued(conn: psycopg.Connection, *, allow_experimental: bool, per_engine: int = 20) -> int:
    """Scheduler tick: per engine, oldest waiting request first, until no
    compatible worker has a free slot (the rest stay queued, in order; one
    engine's backlog never hides another's). Locks go profile -> request ->
    worker, the same order as open/close, and each request is placed in its
    own savepoint: one bad request never stops the tick."""
    placed = 0
    engines = [r["engine"] for r in conn.execute(
        """SELECT DISTINCT p.engine FROM runtime_request q JOIN browser_profile p ON p.id = q.profile_id
           WHERE q.state = 'queued' AND p.deleted_at IS NULL AND p.lifecycle_state = 'ready'""").fetchall()]
    # Desktop profiles (ADR-006) wait for their own machine only: one machine
    # being off never holds back another's, so they never end a pass.
    passes = [(engine, "server") for engine in engines] + [(engine, "desktop") for engine in engines]
    for engine, mode in passes:
        candidates = conn.execute(
            """SELECT q.id, q.profile_id FROM runtime_request q JOIN browser_profile p ON p.id = q.profile_id
               WHERE q.state = 'queued' AND p.deleted_at IS NULL AND p.lifecycle_state = 'ready' AND p.engine = %s
                 AND p.runtime_mode = %s
               ORDER BY q.created_at LIMIT %s""", (engine, mode, per_engine)).fetchall()
        for cand in candidates:
            try:
                with conn.transaction():
                    profile = conn.execute(
                        """SELECT id, workspace_id, engine, engine_build_id, lifecycle_state, deleted_at, identity_request,
                                  runtime_mode, home_worker_id, target_os, roaming, allow_host_drift
                           FROM browser_profile WHERE id = %s FOR UPDATE SKIP LOCKED""", (cand["profile_id"],)).fetchone()
                    req = conn.execute("SELECT * FROM runtime_request WHERE id = %s AND state = 'queued' "
                                       "FOR UPDATE SKIP LOCKED", (cand["id"],)).fetchone() if profile else None
                    if profile is None or req is None or profile["deleted_at"] is not None \
                            or profile["lifecycle_state"] != "ready":
                        continue  # busy elsewhere, gone, or needs recovery first: never jumps ahead of the fix
                    if _place(conn, req, profile, allow_experimental):
                        placed += 1
                        continue
                    still = conn.execute("SELECT state FROM runtime_request WHERE id = %s", (req["id"],)).fetchone()
                if still["state"] == "queued" and mode == "server":
                    break  # no free compatible worker for this engine now
            except Exception as e:  # noqa: BLE001
                with conn.transaction():
                    conn.execute("""UPDATE runtime_request SET state = 'failed', reason = %s, finished_at = now()
                                    WHERE id = %s AND state = 'queued'""", (f"tick:{type(e).__name__}", cand["id"]))
    return placed


def cancel_for_profile(conn: psycopg.Connection, profile_id: UUID, reason: str) -> int:
    """A deleted profile's waiting open goes away with it."""
    return conn.execute("""UPDATE runtime_request SET state = 'cancelled', reason = %s, finished_at = now()
                           WHERE profile_id = %s AND state = 'queued'""", (reason, profile_id)).rowcount


def cancel(conn: psycopg.Connection, profile_id: UUID, operator_id: UUID, is_admin: bool) -> bool:
    req = queued_request(conn, profile_id)
    if req is None:
        return False
    if req["operator_id"] != operator_id and not is_admin:
        raise PlacementError("not_holder", "only the requester or an admin can cancel")
    conn.execute("UPDATE runtime_request SET state = 'cancelled', finished_at = now() WHERE id = %s", (req["id"],))
    return True


def request_close(conn: psycopg.Connection, profile_id: UUID, operator_id: UUID, is_admin: bool) -> dict[str, Any]:
    """A `stop` command for the worker running the profile. A waiting open is
    cancelled instead. Only the holder or an admin closes someone's session."""
    _profile_for_update(conn, profile_id)
    if cancel(conn, profile_id, operator_id, is_admin):
        return status(conn, profile_id)
    live = live_runtime(conn, profile_id)
    if live is None:
        raise PlacementError("not_open", "profile has no runtime")
    if live["requested_by"] not in (None, operator_id) and not is_admin:
        raise PlacementError("not_holder", "only the person who opened it or an admin can close it")
    pending = conn.execute("""SELECT 1 FROM worker_command WHERE runtime_id = %s AND kind = 'stop' AND acked_at IS NULL""",
                           (live["id"],)).fetchone()
    if pending is None:
        conn.execute("""INSERT INTO worker_command (worker_id, kind, runtime_id, payload) VALUES (%s, 'stop', %s, %s)""",
                     (live["worker_id"], live["id"], Jsonb({"requested_by": str(operator_id)})))
    return status(conn, profile_id)


def queue_position(conn: psycopg.Connection, req: dict[str, Any]) -> int:
    return conn.execute("SELECT count(*) AS n FROM runtime_request WHERE state = 'queued' AND created_at <= %s",
                        (req["created_at"],)).fetchone()["n"]


def status(conn: psycopg.Connection, profile_id: UUID) -> dict[str, Any]:
    """What the team sees for one profile: waiting (with position), or the
    live runtime (holder, worker, lease state), or nothing."""
    p = conn.execute("SELECT lifecycle_state FROM browser_profile WHERE id = %s", (profile_id,)).fetchone()
    req = queued_request(conn, profile_id)
    live = live_runtime(conn, profile_id)
    out: dict[str, Any] = {"profile_id": profile_id, "state": p["lifecycle_state"], "queued": None, "runtime": None}
    if req is not None:
        out["queued"] = {"request_id": req["id"], "position": queue_position(conn, req), "since": req["created_at"],
                         "operator_id": req["operator_id"]}
    if live is not None:
        lease = conn.execute("SELECT state, expires_at FROM profile_lease WHERE profile_id = %s AND runtime_id = %s",
                             (profile_id, live["id"])).fetchone()
        stopping = conn.execute("SELECT 1 FROM worker_command WHERE runtime_id = %s AND kind = 'stop' AND acked_at IS NULL",
                                (live["id"],)).fetchone() is not None
        worker = conn.execute(
            "SELECT last_seen_at > now() - make_interval(secs => %s) AS online FROM worker WHERE id = %s",
            (WORKER_FRESH_S, live["worker_id"]),
        ).fetchone()
        out["runtime"] = {"id": live["id"], "worker_id": live["worker_id"], "state": live["state"],
                          "started_at": live["started_at"], "lease": lease["state"] if lease else None,
                          "closing_requested": stopping,
                          "worker_online": bool(worker["online"]) if worker else False,
                          "remote_ready": bool(live.get("remote_url")),
                          "holder": ({"id": live["requested_by"], "name": live["requested_by_name"]}
                                     if live["requested_by"] else None)}
    return out


def mine(conn: psycopg.Connection, operator_id: UUID) -> dict[str, Any]:
    rows = conn.execute(
        """SELECT p.id, p.name, p.engine, p.lifecycle_state, r.id AS runtime_id, r.started_at, NULL::timestamptz AS queued_since,
                  (r.remote_url IS NOT NULL) AS remote_ready
           FROM runtime r JOIN browser_profile p ON p.id = r.profile_id
           WHERE r.requested_by = %(op)s AND r.stop_confirmed_at IS NULL
           UNION ALL
           SELECT p.id, p.name, p.engine, p.lifecycle_state, NULL, NULL, q.created_at, false
           FROM runtime_request q JOIN browser_profile p ON p.id = q.profile_id
           WHERE q.operator_id = %(op)s AND q.state = 'queued'
           ORDER BY 6 NULLS LAST, 7""", {"op": operator_id}).fetchall()
    return {"items": rows, "quota": quota(conn, operator_id), "free_slots": free_slots(conn),
            "workers_online": workers_online(conn)}


def _singleton(conn: psycopg.Connection, step: str) -> bool:
    """A scheduler step that must not run twice at once across coordinator
    processes (transaction-scoped Postgres advisory lock)."""
    return conn.execute("SELECT pg_try_advisory_xact_lock(hashtext(%s)) AS ok", (f"ph-scheduler:{step}",)).fetchone()["ok"]


def heartbeat(conn: psycopg.Connection, operator_id: UUID) -> int:
    """The holder is here: their live runtimes are not idle."""
    return conn.execute("""UPDATE runtime SET last_heartbeat_at = now()
                           WHERE requested_by = %s AND stop_confirmed_at IS NULL""", (operator_id,)).rowcount


def close_idle(conn: psycopg.Connection, idle_minutes: int) -> list[UUID]:
    """Live, active runtimes with no holder heartbeat for `idle_minutes`
    (counted from the start when none ever came) get a normal stop: the
    worker commits the final full, then proves the stop. Audited."""
    rows = conn.execute(
        """SELECT r.id, r.worker_id, r.profile_id, r.requested_by, p.workspace_id,
                  coalesce(r.last_heartbeat_at, r.started_at) AS last_seen
           FROM runtime r JOIN profile_lease l ON l.runtime_id = r.id AND l.state = 'active'
           JOIN browser_profile p ON p.id = r.profile_id
           WHERE r.stop_confirmed_at IS NULL
             AND coalesce(r.last_heartbeat_at, r.started_at) < now() - make_interval(mins => %s)
             AND NOT EXISTS (SELECT 1 FROM worker_command c WHERE c.runtime_id = r.id AND c.kind = 'stop'
                             AND c.acked_at IS NULL)
           FOR UPDATE OF r SKIP LOCKED""", (idle_minutes,)).fetchall()
    for r in rows:
        conn.execute("INSERT INTO worker_command (worker_id, kind, runtime_id, payload) VALUES (%s, 'stop', %s, %s)",
                     (r["worker_id"], r["id"], Jsonb({"reason": "auto_close_idle"})))
        conn.execute(
            """INSERT INTO audit_event (workspace_id, actor_kind, action, target_kind, target_id, profile_id, details)
               VALUES (%s, 'system', 'runtime.auto_close_idle', 'runtime', %s, %s, %s)""",
            (r["workspace_id"], r["id"], r["profile_id"],
             Jsonb({"idle_minutes": idle_minutes, "last_seen": r["last_seen"].isoformat(),
                    "holder": str(r["requested_by"]) if r["requested_by"] else None})))
    return [r["id"] for r in rows]


def reap_expired_online_runtimes(conn: psycopg.Connection) -> list[UUID]:
    """Dispatch `stop` to online workers whose runtime lease has expired without stop confirmation."""
    rows = conn.execute(
        """SELECT r.id, r.worker_id
             FROM runtime r
             JOIN profile_lease l ON l.runtime_id = r.id
             JOIN worker w ON w.id = r.worker_id
            WHERE r.stop_confirmed_at IS NULL
              AND l.state = 'expired'
              AND w.last_seen_at > now() - make_interval(secs => %s)
              AND NOT EXISTS (
                  SELECT 1 FROM worker_command c
                   WHERE c.runtime_id = r.id AND c.kind = 'stop' AND c.acked_at IS NULL
              )
            FOR UPDATE OF r SKIP LOCKED""",
        (WORKER_FRESH_S,),
    ).fetchall()
    for r in rows:
        conn.execute(
            "INSERT INTO worker_command (worker_id, kind, runtime_id, payload) VALUES (%s, 'stop', %s, %s)",
            (r["worker_id"], r["id"], Jsonb({"reason": "reap_expired_lease"})),
        )
    return [r["id"] for r in rows]


def tick(tx: Any, *, allow_experimental: bool, r0: dict[str, Any] | None = None,
         idle_minutes: int | None = None) -> dict[str, Any]:
    """Coordinator housekeeping, each step in its own transaction: expire
    past-deadline leases (never renewed again), place waiting opens, give new
    profiles' identity jobs to workers, and (with `r0` = store, quarantine
    dir, master key) finish an r0 whose commit was interrupted."""
    from . import initial

    with tx() as c:
        expired = core.expire_leases(c)
    with tx() as c:
        if _singleton(c, "reap-expired"):
            reap_expired_online_runtimes(c)
    with tx() as c:
        placed = place_queued(c, allow_experimental=allow_experimental)
    with tx() as c:
        # One dispatcher at a time when several coordinator processes tick.
        jobs = (initial.dispatch_identity_jobs(c, allow_experimental=allow_experimental)
                if _singleton(c, "identity-jobs") else 0)
    # Safe to run concurrently: one snapshot per operation is a DB constraint, a loser's attempt just fails.
    finished = initial.finish_pending_r0(tx, **r0) if r0 else 0
    idle: list[UUID] = []
    if idle_minutes:
        with tx() as c:
            idle = close_idle(c, idle_minutes)
    return {"expired": expired, "placed": placed, "identity_jobs": jobs, "r0_finished": finished, "idle_closed": idle}


def run_scheduler(tx: Any, stop: Any, *, allow_experimental: bool, every_s: float = 2.0,
                  on_error: Any = None, r0: dict[str, Any] | None = None, idle_minutes: int | None = None) -> None:
    """The tick loop (a thread in the worker API process). Errors are
    reported and the loop goes on; a tick never holds a transaction open."""
    while not stop.wait(every_s):
        try:
            tick(tx, allow_experimental=allow_experimental, r0=r0, idle_minutes=idle_minutes)
        except Exception as e:  # noqa: BLE001
            if on_error is not None:
                on_error(e)
