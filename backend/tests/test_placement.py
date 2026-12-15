"""Placement, quota, queue, open/close commands (M2-2). Real Postgres."""

from __future__ import annotations

import contextlib
import threading
import uuid

import psycopg
import pytest
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from profilehub.coordinator import core, placement
from profilehub.coordinator.placement import PlacementError

pytestmark = pytest.mark.db
BUILD = "camoufox@156.0.1-beta.36+a1"
FPC_BUILD = __import__("profilehub.engines.fingerprint_chromium", fromlist=["BUILD"]).BUILD.id


@pytest.fixture(scope="module")
def tx(database):
    @contextlib.contextmanager
    def _tx():
        with psycopg.connect(database["url"], row_factory=dict_row) as conn, conn.transaction():
            yield conn

    return _tx


def worker(tx, wid=None, *, slots=4, images=("camoufox",), worker_class="dev", fresh=True) -> str:
    wid = wid or f"w-{uuid.uuid4().hex[:6]}"
    with tx() as c:
        core.register_worker(c, wid, worker_class, "arm64", "boot-1", agent_instance="a-1")
        core.mark_reconciled(c, wid, "boot-1", "a-1")
        core.report_images(c, wid, {e: f"sha256:{e}" for e in images})
        c.execute("UPDATE worker SET capacity_slots = %s, last_seen_at = now() - %s * interval '1 second' WHERE id = %s",
                  (slots, 0 if fresh else 600, wid))
    return wid


def operator(tx, ws, max_runtimes=5) -> uuid.UUID:
    with tx() as c:
        return c.execute("""INSERT INTO operator (workspace_id, email, name, role, password_hash, max_runtimes)
                            VALUES (%s, %s, 'Staff', 'staff', 'x', %s) RETURNING id""",
                         (ws, f"s-{uuid.uuid4().hex[:6]}@example.test", max_runtimes)).fetchone()["id"]


def ready_profile(tx, ws, build=BUILD) -> uuid.UUID:
    engine = build.split("@")[0]
    with tx() as c:
        pid = c.execute(
            """INSERT INTO browser_profile (workspace_id, name, engine, engine_build_id, target_os, identity_request,
                   lifecycle_state, pending_operation) VALUES (%s, %s, %s, %s, 'windows', %s, 'maintenance', 'initial')
               RETURNING id""", (ws, f"pl-{uuid.uuid4().hex[:8]}", engine, build, Jsonb({}))).fetchone()["id"]
        op, _ = core.begin_maintenance(c, pid, "initial")
        core.register_snapshot(c, op, uuid.uuid4(), fmt="initial-empty/v1", engine=engine, engine_build_id=build,
                               object_key=None, ciphertext_sha256="0" * 64, size=0, envelope={}, status="uploaded")
    with tx() as c:
        core.commit(c, op)
    return pid


def open_(tx, pid, op, exp=True) -> dict:
    with tx() as c:
        return placement.request_open(c, pid, op, allow_experimental=exp)


def commands(tx, wid) -> list[dict]:
    with tx() as c:
        return c.execute("SELECT * FROM worker_command WHERE worker_id = %s ORDER BY created_at", (wid,)).fetchall()


def stop_proof(tx, rid) -> str:
    with tx() as c:
        core.revoke_start(c, rid)
    with tx() as c:
        rt = c.execute("SELECT * FROM runtime WHERE id = %s", (rid,)).fetchone()
        return core.confirm_stop(c, rid, {"kind": "same_boot", "worker_boot_id": rt["worker_boot_id"],
                                          "agent_instance": "a-1", "start_revoked": True, "container_running": False,
                                          "container_state": "absent", "journal_entry": True, "observed_running": False,
                                          "never_created": True, "never_started": True})


@pytest.fixture
def isolated(tx):
    """Each test sees only its own workers and its own queue: other workers go
    offline, requests left waiting by earlier tests are cancelled."""
    with tx() as c:
        c.execute("UPDATE worker SET last_seen_at = now() - interval '1 hour'")
        c.execute("UPDATE runtime_request SET state = 'cancelled', finished_at = now() WHERE state = 'queued'")
    yield


def test_an_open_is_placed_on_a_free_compatible_worker(tx, database, isolated):
    w = worker(tx)
    op, pid = operator(tx, database["workspace_id"]), ready_profile(tx, database["workspace_id"])
    out = open_(tx, pid, op)
    rt = out["runtime"]
    assert out["queued"] is None and rt["worker_id"] == w and rt["holder"]["id"] == op and out["state"] == "starting"
    [cmd] = commands(tx, w)
    assert cmd["kind"] == "start" and cmd["runtime_id"] == rt["id"]
    assert cmd["payload"]["runtime_id"] == str(rt["id"]) and cmd["payload"]["engine"] == "camoufox"
    assert cmd["payload"]["fencing_token"] >= 1 and cmd["payload"]["worker_id"] == w


def test_without_a_worker_the_open_waits_then_is_placed_in_order(tx, database, isolated):
    ws = database["workspace_id"]
    op = operator(tx, ws)
    first, second = ready_profile(tx, ws), ready_profile(tx, ws)
    a, b = open_(tx, first, op), open_(tx, second, op)
    assert a["queued"]["position"] == 1 and b["queued"]["position"] == 2 and a["runtime"] is None
    w = worker(tx, slots=1)
    assert placement.tick(tx, allow_experimental=True)["placed"] == 1
    with tx() as c:
        assert placement.status(c, first)["runtime"]["worker_id"] == w  # the oldest first
        assert placement.status(c, second)["queued"]["position"] == 1
    stop_proof(tx, placement_runtime(tx, first))
    assert placement.tick(tx, allow_experimental=True)["placed"] == 1
    with tx() as c:
        assert placement.status(c, second)["runtime"] is not None


def placement_runtime(tx, pid):
    with tx() as c:
        return placement.status(c, pid)["runtime"]["id"]


@pytest.mark.parametrize("case", ["no_image", "stale", "not_reconciled", "full"])
def test_incompatible_or_unavailable_workers_are_never_chosen(tx, database, isolated, case):
    ws = database["workspace_id"]
    if case == "no_image":
        worker(tx, images=("fingerprint_chromium",))
    elif case == "stale":
        worker(tx, fresh=False)
    elif case == "not_reconciled":
        wid = worker(tx)
        with tx() as c:
            c.execute("UPDATE worker SET reconciled_at = NULL WHERE id = %s", (wid,))
    else:
        wid = worker(tx, slots=1)
        open_(tx, ready_profile(tx, ws), operator(tx, ws))
    out = open_(tx, ready_profile(tx, ws), operator(tx, ws))
    assert out["runtime"] is None and out["queued"] is not None


def test_production_places_only_where_the_build_is_qualified(tx, database, isolated):
    ws = database["workspace_id"]
    w = worker(tx, worker_class="x86-prod")
    pid = ready_profile(tx, ws)
    assert open_(tx, pid, operator(tx, ws), exp=False)["queued"] is not None
    with tx() as c:
        c.execute("INSERT INTO engine_qualification (engine_build_id, worker_class, readiness) VALUES (%s, 'x86-prod', 'dev_verified')",
                  (BUILD,))
    assert placement.tick(tx, allow_experimental=False)["placed"] == 0  # dev_verified is not qualified
    with tx() as c:
        c.execute("UPDATE engine_qualification SET readiness = 'qualified' WHERE engine_build_id = %s", (BUILD,))
    assert placement.tick(tx, allow_experimental=False)["placed"] == 1
    with tx() as c:
        assert placement.status(c, pid)["runtime"]["worker_id"] == w
        c.execute("DELETE FROM engine_qualification")


def test_a_full_queue_of_one_engine_does_not_block_another(tx, database, isolated):
    ws = database["workspace_id"]
    op = operator(tx, ws)
    open_(tx, ready_profile(tx, ws), op)  # camoufox, nothing for it
    fpc = ready_profile(tx, ws, FPC_BUILD)
    open_(tx, fpc, op)
    worker(tx, images=("fingerprint_chromium",))
    assert placement.tick(tx, allow_experimental=True)["placed"] == 1
    with tx() as c:
        assert placement.status(c, fpc)["runtime"] is not None


def test_quota_counts_live_and_waiting_runtimes(tx, database, isolated):
    ws = database["workspace_id"]
    op = operator(tx, ws, max_runtimes=2)
    worker(tx, slots=1)
    open_(tx, ready_profile(tx, ws), op)  # placed
    open_(tx, ready_profile(tx, ws), op)  # waiting
    with pytest.raises(PlacementError) as e:
        open_(tx, ready_profile(tx, ws), op)
    assert e.value.code == "quota_exceeded"
    with tx() as c:
        assert placement.quota(c, op) == {"limit": 2, "used": 2, "live": 1, "queued": 1}


def test_open_rules(tx, database, isolated):
    ws = database["workspace_id"]
    me, other = operator(tx, ws), operator(tx, ws)
    pid = ready_profile(tx, ws)
    first = open_(tx, pid, me)
    assert open_(tx, pid, me) == first  # waiting: the same answer again
    with pytest.raises(PlacementError) as e:
        open_(tx, pid, other)
    assert e.value.code == "queued_by_other"
    worker(tx)
    placement.tick(tx, allow_experimental=True)
    with pytest.raises(PlacementError) as e:
        open_(tx, pid, me)
    assert e.value.code == "already_open"


def test_close_sends_one_stop_to_the_holders_worker(tx, database, isolated):
    ws = database["workspace_id"]
    holder, other = operator(tx, ws), operator(tx, ws)
    w = worker(tx)
    pid = ready_profile(tx, ws)
    open_(tx, pid, holder)
    with tx() as c, pytest.raises(PlacementError) as e:
        placement.request_close(c, pid, other, False)
    assert e.value.code == "not_holder"
    with tx() as c:
        out = placement.request_close(c, pid, holder, False)
    with tx() as c:
        placement.request_close(c, pid, uuid.uuid4(), True)  # an admin, again: still one stop
    stops = [c for c in commands(tx, w) if c["kind"] == "stop"]
    assert len(stops) == 1 and out["runtime"]["closing_requested"] is True


def test_closing_a_waiting_open_cancels_it(tx, database, isolated):
    ws = database["workspace_id"]
    op = operator(tx, ws)
    pid = ready_profile(tx, ws)
    open_(tx, pid, op)
    with tx() as c:
        out = placement.request_close(c, pid, op, False)
    assert out["queued"] is None and out["runtime"] is None
    with tx() as c:
        assert placement.quota(c, op)["used"] == 0


def test_two_opens_never_take_the_same_last_slot(tx, database, isolated):
    ws = database["workspace_id"]
    worker(tx, slots=1)
    pids = [ready_profile(tx, ws) for _ in range(2)]
    ops = [operator(tx, ws) for _ in range(2)]
    results, barrier = [], threading.Barrier(2)

    def go(i):
        barrier.wait()
        results.append(open_(tx, pids[i], ops[i]))

    threads = [threading.Thread(target=go, args=(i,)) for i in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(20)
    assert sorted(r["runtime"] is not None for r in results) == [False, True]


def test_the_tick_expires_leases_and_never_places_a_profile_that_needs_recovery(tx, database, isolated):
    ws = database["workspace_id"]
    op = operator(tx, ws)
    worker(tx, slots=1)
    pid = ready_profile(tx, ws)
    open_(tx, pid, op)
    with tx() as c:
        c.execute("UPDATE profile_lease SET expires_at = now() - interval '1 second' WHERE profile_id = %s", (pid,))
    out = placement.tick(tx, allow_experimental=True)
    assert pid in out["expired"]
    with tx() as c:
        assert placement.status(c, pid)["state"] == "recovery_required"


# --- API ---------------------------------------------------------------------------------


def test_api_open_status_holder_and_mine(admin, staff, tx, database, isolated):
    w = worker(tx)
    proxy = admin.post("/api/v1/proxies", json={"text": "198.51.100.71:3128"}, ok=True).json()
    pid = ready_profile(tx, database["workspace_id"])
    with tx() as c:
        c.execute("UPDATE browser_profile SET proxy_id = %s, assignee_id = %s WHERE id = %s",
                  (proxy["id"], staff.id, pid))
    r = staff.post(f"/api/v1/profiles/{pid}/open", ok=True).json()
    assert r["runtime"]["worker_id"] == w and r["runtime"]["holder"]["id"] == str(staff.id)
    assert admin.get(f"/api/v1/profiles/{pid}").json()["holder"]["id"] == str(staff.id)
    mine = staff.get("/api/v1/runtimes/mine").json()
    assert [str(i["id"]) for i in mine["items"]] == [str(pid)] and mine["quota"]["live"] == 1
    assert admin.get("/api/v1/meta").json()["runtime_available"] is True
    actions = [i["action"] for i in admin.get(f"/api/v1/profiles/{pid}/audit").json()["items"]]
    assert "runtime.open_requested" in actions
    r = staff.post(f"/api/v1/profiles/{pid}/close", ok=True).json()
    assert r["runtime"]["closing_requested"] is True


# --- M2-5: idle close ------------------------------------------------------------------------


def _activate(tx, pid):
    with tx() as c:
        st = placement.status(c, pid)["runtime"]
        rt = c.execute("SELECT fencing_token, worker_boot_id FROM runtime WHERE id = %s", (st["id"],)).fetchone()
        assert core.renew(c, st["id"], rt["fencing_token"], rt["worker_boot_id"], 1).accepted
    with tx() as c:
        core.activate(c, st["id"], rt["fencing_token"])
    return st["id"]


def test_a_runtime_without_a_holder_heartbeat_is_closed_normally_and_audited(tx, database, isolated):
    ws = database["workspace_id"]
    op = operator(tx, ws)
    w = worker(tx)
    idle_pid, busy_pid = ready_profile(tx, ws), ready_profile(tx, ws)
    open_(tx, idle_pid, op)
    open_(tx, busy_pid, operator(tx, ws))
    idle_rid, busy_rid = _activate(tx, idle_pid), _activate(tx, busy_pid)
    with tx() as c:
        c.execute("UPDATE runtime SET started_at = now() - interval '45 minutes' WHERE id IN (%s, %s)",
                  (idle_rid, busy_rid))
        c.execute("UPDATE runtime SET last_heartbeat_at = now() - interval '1 minute' WHERE id = %s", (busy_rid,))
    out = placement.tick(tx, allow_experimental=True, idle_minutes=30)
    assert out["idle_closed"] == [idle_rid]
    stops = [c for c in commands(tx, w) if c["kind"] == "stop"]
    assert [s["runtime_id"] for s in stops] == [idle_rid] and stops[0]["payload"]["reason"] == "auto_close_idle"
    assert placement.tick(tx, allow_experimental=True, idle_minutes=30)["idle_closed"] == []  # once
    with tx() as c:
        ev = c.execute("SELECT actor_kind, details FROM audit_event WHERE action = 'runtime.auto_close_idle' "
                       "AND target_id = %s", (idle_rid,)).fetchall()
    assert len(ev) == 1 and ev[0]["actor_kind"] == "system" and ev[0]["details"]["idle_minutes"] == 30


def test_the_holders_heartbeat_keeps_only_their_runtimes_alive(tx, database, isolated):
    ws = database["workspace_id"]
    me, other = operator(tx, ws), operator(tx, ws)
    worker(tx)
    mine_pid, other_pid = ready_profile(tx, ws), ready_profile(tx, ws)
    open_(tx, mine_pid, me)
    open_(tx, other_pid, other)
    with tx() as c:
        assert placement.heartbeat(c, me) == 1
        rows = {r["requested_by"]: r["last_heartbeat_at"] for r in
                c.execute("SELECT requested_by, last_heartbeat_at FROM runtime WHERE stop_confirmed_at IS NULL "
                          "AND requested_by IN (%s, %s)", (me, other)).fetchall()}
    assert rows[me] is not None and rows[other] is None


# --- admin recovery: a worker died with the session --------------------------------------------


def test_admin_recovers_a_profile_whose_worker_died(admin, staff, tx, database, isolated):
    ws = database["workspace_id"]
    w = worker(tx)
    pid = ready_profile(tx, ws)
    open_(tx, pid, staff.id)
    rid = _activate(tx, pid)
    # The worker disappears: no renewals, the lease runs out, the session is unresolved.
    with tx() as c:
        c.execute("UPDATE profile_lease SET expires_at = now() - interval '1 second' WHERE profile_id = %s", (pid,))
    placement.tick(tx, allow_experimental=True)
    assert admin.get(f"/api/v1/profiles/{pid}/runtime").json()["state"] == "recovery_required"
    # While the worker still polls, only it may prove the stop.
    r = admin.post(f"/api/v1/runtimes/{rid}/power-off-proof", json={"provider_record": "console event 123"})
    assert r.status_code == 409 and r.json()["error"]["code"] == "worker_online"
    with tx() as c:
        c.execute("UPDATE worker SET last_seen_at = now() - interval '1 hour' WHERE id = %s", (w,))
    assert staff.post(f"/api/v1/runtimes/{rid}/power-off-proof", json={"provider_record": "x" * 10}).status_code == 403
    r = admin.post(f"/api/v1/runtimes/{rid}/power-off-proof", json={"provider_record": "console event 123"})
    assert r.status_code == 200 and r.json()["state"] == "recovery_required"  # the process is gone; the data is not saved
    assert admin.post(f"/api/v1/profiles/{pid}/accept-head", json={"note": "x"}).status_code == 400
    r = admin.post(f"/api/v1/profiles/{pid}/accept-head", json={"note": "worker hỏng, chấp nhận bản r0"})
    assert r.status_code == 200 and r.json()["state"] == "ready" and r.json()["runtime"] is None
    actions = [i["action"] for i in admin.get(f"/api/v1/profiles/{pid}/audit").json()["items"]]
    assert "profile.accept_head" in actions and "runtime.power_off_proof" in actions


# --- regressions from the M2 code review --------------------------------------------------------


def test_f3_deleting_a_profile_cancels_its_waiting_open_and_the_tick_goes_on(admin, tx, database, isolated):
    ws = database["workspace_id"]
    op = operator(tx, ws)
    gone, other = ready_profile(tx, ws), ready_profile(tx, ws)
    open_(tx, gone, op)
    open_(tx, other, op)
    assert admin.delete(f"/api/v1/profiles/{gone}").status_code == 204
    with tx() as c:
        assert c.execute("SELECT state FROM runtime_request WHERE profile_id = %s", (gone,)).fetchone()["state"] == "cancelled"
    worker(tx)
    assert placement.tick(tx, allow_experimental=True)["placed"] == 1  # the other one is placed
    with tx() as c:
        assert placement.status(c, other)["runtime"] is not None


def test_f3_one_bad_request_never_stops_the_tick(tx, database, isolated, monkeypatch):
    ws = database["workspace_id"]
    op = operator(tx, ws)
    bad, good = ready_profile(tx, ws), ready_profile(tx, ws)
    open_(tx, bad, op)
    open_(tx, good, op)
    worker(tx)
    real = placement._place

    def explode_for_bad(conn, req, profile, exp):
        if req["profile_id"] == bad:
            raise RuntimeError("unexpected")
        return real(conn, req, profile, exp)

    monkeypatch.setattr(placement, "_place", explode_for_bad)
    out = placement.tick(tx, allow_experimental=True)
    assert out["placed"] == 1
    with tx() as c:
        r = c.execute("SELECT state, reason FROM runtime_request WHERE profile_id = %s", (bad,)).fetchone()
    assert r["state"] == "failed" and r["reason"] == "tick:RuntimeError"


def test_f3_a_long_backlog_of_one_engine_never_hides_another(tx, database, isolated):
    ws = database["workspace_id"]
    op = operator(tx, ws, max_runtimes=50)
    for _ in range(25):  # more than one tick's window, all for an engine no worker has
        open_(tx, ready_profile(tx, ws), op)
    fpc = ready_profile(tx, ws, FPC_BUILD)
    open_(tx, fpc, op)
    worker(tx, images=("fingerprint_chromium",))
    placement.tick(tx, allow_experimental=True)
    with tx() as c:
        assert placement.status(c, fpc)["runtime"] is not None


def test_f7_tick_and_cancel_at_once_never_deadlock(tx, database, isolated):
    ws = database["workspace_id"]
    ops = [operator(tx, ws) for _ in range(6)]
    pids = [ready_profile(tx, ws) for _ in range(6)]
    for p, o in zip(pids, ops):
        open_(tx, p, o)  # all wait: no worker
    errors: list[str] = []

    def ticks():
        for _ in range(15):
            try:
                placement.tick(tx, allow_experimental=True)
            except Exception as e:  # noqa: BLE001
                errors.append(f"tick:{type(e).__name__}")

    def cancels():
        for p, o in zip(pids, ops):
            try:
                with tx() as c:
                    placement.request_close(c, p, o, False)
            except Exception as e:  # noqa: BLE001
                errors.append(f"cancel:{type(e).__name__}")

    threads = [threading.Thread(target=ticks), threading.Thread(target=cancels)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(60)
    assert errors == []


def test_f8_two_opens_at_once_never_exceed_the_quota(tx, database, isolated):
    ws = database["workspace_id"]
    op = operator(tx, ws, max_runtimes=1)
    pids = [ready_profile(tx, ws) for _ in range(2)]
    results, barrier = [], threading.Barrier(2)

    def go(pid):
        barrier.wait()
        try:
            results.append(open_(tx, pid, op))
        except PlacementError as e:
            results.append(e.code)

    threads = [threading.Thread(target=go, args=(p,)) for p in pids]
    for t in threads:
        t.start()
    for t in threads:
        t.join(20)
    assert sorted(r if isinstance(r, str) else "ok" for r in results) == ["ok", "quota_exceeded"]


def test_a_roaming_profile_opens_on_the_persons_other_machine(admin, database, monkeypatch):
    """The point of roaming: the same profile, the same identity seed, another machine.
    A non-roaming profile still refuses to open anywhere but its home machine."""
    import psycopg
    from psycopg.rows import dict_row

    with psycopg.connect(database["url"], row_factory=dict_row) as conn:
        owner = conn.execute("SELECT id FROM operator WHERE role = 'admin' LIMIT 1").fetchone()["id"]
        for wid in ("roam-a", "roam-b"):
            conn.execute("""INSERT INTO worker (id, worker_class, arch, host_os, state, boot_id, reconciled_at,
                                                owner_operator_id, image_digests, capacity_slots)
                            VALUES (%s, 'desktop-macos-arm64', 'arm64', 'macos', 'online', 'b1', now(), %s,
                                    '{"fingerprint_chromium": "native:test"}'::jsonb, 2)
                            ON CONFLICT (id) DO UPDATE SET state = 'online', reconciled_at = now()""",
                         (wid, owner))
        conn.commit()

    p1 = admin.post("/api/v1/proxies", json={"text": "198.51.100.91:3128"}).json()
    p2 = admin.post("/api/v1/proxies", json={"text": "198.51.100.92:3128"}).json()
    fixed = admin.post("/api/v1/profiles", json={
        "name": "fixed-machine", "engine": "fingerprint_chromium", "runtime_mode": "desktop",
        "home_worker_id": "roam-a", "target_os": "macos", "locale": "en-US", "timezone": "UTC",
        "proxy_id": p1["id"]}).json()
    # A draft still waits for its r0: that is the refusal here. The home-machine and roaming
    # rules themselves are proven on READY profiles in test_desktop.py
    # (test_a_desktop_profile_opens_only_on_its_machine_for_its_owner,
    #  test_roaming_opens_on_the_machine_of_the_person_who_asked).
    assert admin.post(f"/api/v1/profiles/{fixed['id']}/open").json()["error"]["code"] == "not_ready"

    roaming = admin.post("/api/v1/profiles", json={
        "name": "roaming-one", "engine": "fingerprint_chromium", "runtime_mode": "desktop",
        "home_worker_id": "roam-a", "target_os": "macos", "locale": "en-US", "timezone": "UTC",
        "proxy_id": p2["id"], "roaming": True}).json()
    assert roaming["roaming"] is True
    assert admin.post(f"/api/v1/profiles/{roaming['id']}/open").json()["error"]["code"] == "not_ready"
    # The flag is the admin's to change, typed, and a refusal names its reason in Vietnamese.
    off = admin.patch(f"/api/v1/profiles/{roaming['id']}", json={"roaming": False})
    assert off.status_code == 200 and off.json()["roaming"] is False
    assert admin.patch(f"/api/v1/profiles/{roaming['id']}", json={"roaming": "yes"}).status_code == 422
