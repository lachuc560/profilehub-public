"""Desktop mode (ADR-006): the browser runs on a person's own Mac / PC.

A desktop agent's owner comes from its credential; a desktop profile has one
home machine, gets that machine's OS, opens only there and only for the person
at it; server profiles never land on a desktop machine; the native backend's
process checks never count a stranger's process (or a reused PID) as ours."""

from __future__ import annotations

import contextlib
import json
import subprocess
import sys
import time
import uuid
from pathlib import Path

import psycopg
import pytest
from psycopg.rows import dict_row

from profilehub.coordinator import core, initial, placement, worker_ops
from profilehub.engines.contract import IncompatibleWorker, WorkerClass
from profilehub.engines.fingerprint_chromium import BUILD as FPC
from profilehub.engines.fingerprint_chromium import FingerprintChromiumProvider
from profilehub.engines.shardx_chromium import BUILD as SHARDX
from profilehub.services import profiles
from profilehub.services.common import Ctx, ServiceError

sys.path.insert(0, str(Path(__file__).parent))
from test_placement import open_, operator, ready_profile, worker  # noqa: E402

# --- coordinator and services (real Postgres) ---------------------------------------


@pytest.fixture(scope="module")
def tx(database):
    @contextlib.contextmanager
    def _tx():
        with psycopg.connect(database["url"], row_factory=dict_row) as conn, conn.transaction():
            yield conn

    return _tx


def desktop(tx, owner, *, host_os="macos", arch="arm64", fresh=True) -> str:
    wid = f"d-{uuid.uuid4().hex[:6]}"
    with tx() as c:
        worker_ops.create_credential(c, wid, owner_operator_id=owner)
        core.register_worker(c, wid, f"desktop-{host_os}-{arch}", arch, "boot-1", agent_instance="a-1",
                             host_os=host_os)
        core.mark_reconciled(c, wid, "boot-1", "a-1")
        core.report_images(c, wid, {"fingerprint_chromium": "native:x"})
        c.execute("UPDATE worker SET cpu_count = 10, last_seen_at = now() - %s * interval '1 second' WHERE id = %s",
                  (0 if fresh else 600, wid))
    return wid


def ctx(ws, op, role="admin") -> Ctx:
    return Ctx(operator_id=op, workspace_id=ws, role=role, name="t")


def create(tx, c_, **data):
    body = {"name": f"dk-{uuid.uuid4().hex[:6]}", "engine": "fingerprint_chromium", "runtime_mode": "desktop",
            "locale": "en-US", "timezone": "America/New_York", **data}
    with tx() as c:
        return profiles.create(c, c_, body, allow_experimental=True)


@pytest.mark.db
def test_the_owner_comes_from_the_credential_never_from_the_agent(tx, database):
    ws = database["workspace_id"]
    owner = operator(tx, ws)
    wid = desktop(tx, owner)
    with tx() as c:
        row = c.execute("SELECT host_os, owner_operator_id FROM worker WHERE id = %s", (wid,)).fetchone()
    assert row["host_os"] == "macos" and row["owner_operator_id"] == owner
    lone = f"d-{uuid.uuid4().hex[:6]}"
    with tx() as c:
        worker_ops.create_credential(c, lone)  # no person: a desktop agent with it is refused
    with pytest.raises(core.CoordinatorError) as e, tx() as c:
        core.register_worker(c, lone, "desktop", "arm64", "b", host_os="windows")
    assert e.value.code == "worker_owner_mismatch"
    owned = f"w-{uuid.uuid4().hex[:6]}"
    with tx() as c:
        worker_ops.create_credential(c, owned, owner_operator_id=owner)  # a Linux worker must not have a person
    with pytest.raises(core.CoordinatorError) as e, tx() as c:
        core.register_worker(c, owned, "dev", "amd64", "b")
    assert e.value.code == "worker_owner_mismatch"


@pytest.mark.db
def test_a_desktop_profile_takes_its_machines_os_and_refuses_another(tx, database):
    ws = database["workspace_id"]
    owner = operator(tx, ws)
    mac = desktop(tx, owner)
    p = create(tx, ctx(ws, owner), home_worker_id=mac)
    assert p["runtime_mode"] == "desktop" and p["target_os"] == "macos" and p["home_machine"]["id"] == mac
    assert p["home_machine"]["owner"]["id"] == owner
    for bad, code in (({"target_os": "windows"}, "desktop_os_mismatch"), ({"engine": "camoufox"}, "desktop_engine"),
                      ({"home_worker_id": "nope"}, "bad_home_machine")):
        with pytest.raises(ServiceError) as e:
            create(tx, ctx(ws, owner), **{"home_worker_id": mac, **bad})
        assert e.value.code == code
    # Without naming a machine: the creator's only one; none or several must be explicit.
    assert create(tx, ctx(ws, owner))["home_machine"]["id"] == mac


def shardx_ready(tx, c_, **data) -> dict:
    """A ShardX profile created through the service, then given its typed r0 so it is
    really `ready`: the host lock is only reached past the `not_ready` check."""
    p = create(tx, c_, engine="shardx_chromium", **data)
    with tx() as c:
        op, _ = core.begin_maintenance(c, p["id"], "initial")
        core.register_snapshot(c, op, uuid.uuid4(), fmt="initial-empty/v1", engine=p["engine"],
                               engine_build_id=c.execute("SELECT engine_build_id FROM browser_profile WHERE id = %s",
                                                         (p["id"],)).fetchone()["engine_build_id"],
                               object_key=None, ciphertext_sha256="0" * 64, size=0, envelope={}, status="uploaded")
    with tx() as c:
        core.commit(c, op)
        state = c.execute("SELECT lifecycle_state FROM browser_profile WHERE id = %s", (p["id"],)).fetchone()
    assert state["lifecycle_state"] == "ready"
    return p


def with_shardx(tx, wid) -> str:
    with tx() as c:
        core.report_images(c, wid, {"fingerprint_chromium": "native:x", "shardx_chromium": "native:y"})
        c.execute("UPDATE worker SET last_seen_at = now() WHERE id = %s", (wid,))
    return wid


@pytest.mark.db
def test_a_shardx_desktop_profile_takes_its_machines_os_unless_drift_is_allowed(tx, database):
    """Host lock (migration 0020): the ShardX build differs per platform, so a profile is
    created for the OS of the machine that will run it. A Windows persona on a Mac needs
    the explicit, audited `allow_host_drift`; otherwise it could be created and never opened."""
    ws = database["workspace_id"]
    owner = operator(tx, ws)
    mac = desktop(tx, owner)
    p = create(tx, ctx(ws, owner), home_worker_id=mac, engine="shardx_chromium")
    assert p["target_os"] == "macos" and p["allow_host_drift"] is False
    # A marketplace preset names Windows; on a Mac it keeps its locale and URLs, not its OS.
    q = create(tx, ctx(ws, owner), home_worker_id=mac, engine="shardx_chromium", preset="ebay-us")
    assert q["target_os"] == "macos"
    with pytest.raises(ServiceError) as e:
        create(tx, ctx(ws, owner), home_worker_id=mac, engine="shardx_chromium", target_os="windows", preset=None)
    assert e.value.code == "desktop_os_mismatch"
    drift = create(tx, ctx(ws, owner), home_worker_id=mac, engine="shardx_chromium", allow_host_drift=True)
    assert drift["target_os"] == "windows" and drift["allow_host_drift"] is True
    with tx() as c:
        logged = c.execute("SELECT details FROM audit_event WHERE action = 'profile.create' AND target_id = %s",
                           (drift["id"],)).fetchone()
    assert logged["details"]["allow_host_drift"] is True
    # The flag lifts a lock only ShardX has: it is not stored on another engine.
    assert create(tx, ctx(ws, owner), home_worker_id=mac, allow_host_drift=True)["allow_host_drift"] is False


@pytest.mark.db
def test_two_shardx_profiles_never_claim_the_same_machine(tx, database):
    """A shared GPU + screen + font set is a link a site can draw between two accounts.

    A machine is a (captured device, screen, cores) triple (decision 20/11/2026): the same
    capture may serve twice only with another screen/CPU combination. The claim counts
    from create time, so profiles made back to back, none with an identity yet, never
    collide (that is the batch-create case)."""
    ws = database["workspace_id"]
    owner = operator(tx, ws)
    mac = desktop(tx, owner)
    seen = []
    for _ in range(12):
        with tx() as c:
            p = profiles.create(c, ctx(ws, owner), {
                "name": f"dx-{uuid.uuid4().hex[:6]}", "engine": "shardx_chromium", "runtime_mode": "desktop",
                "home_worker_id": mac, "locale": "en-US", "timezone": "America/New_York"}, allow_experimental=True)
        with tx() as c:  # pinned on the identity request at create time
            row = c.execute("""SELECT identity_request->>'persona' AS persona,
                                      identity_request->>'persona_variant' AS variant, fingerprint_summary
                               FROM browser_profile WHERE id = %s""", (p["id"],)).fetchone()
        assert row["persona"] and row["fingerprint_summary"] is None
        seen.append((row["persona"], row["variant"]))
    assert len(set(seen)) == len(seen), seen
    # Same device asked for again (same seed -> same starting capture, same screen/CPU): it moves on.
    with tx() as c:
        seed = c.execute("SELECT fingerprint_seed FROM browser_profile WHERE id = %s", (p["id"],)).fetchone()
        again = profiles._free_persona(c, ws, "macos", seed["fingerprint_seed"], wanted_variant=seen[-1][1])
    assert again != seen[-1] and again not in seen


@pytest.mark.db
def test_the_host_lock_binds_the_worker_that_is_chosen(tx, database):
    """The engine build differs per platform (158 on Windows, 157 on macOS): opening the
    same account on both would change the browser version mid-life, the "two devices"
    signal. The lock is on the machine that actually runs the profile: another machine
    of the right OS being online never lets it open on the wrong one."""
    ws = database["workspace_id"]
    owner = operator(tx, ws)
    mac = with_shardx(tx, desktop(tx, owner))
    pc = with_shardx(tx, desktop(tx, owner, host_os="windows", arch="amd64"))
    # A Windows persona whose home is the Mac (a row from before the create-time rule).
    p = shardx_ready(tx, ctx(ws, owner), home_worker_id=mac)
    with tx() as c:
        c.execute("UPDATE browser_profile SET target_os = 'windows' WHERE id = %s", (p["id"],))
    with pytest.raises(placement.PlacementError) as e:
        open_(tx, p["id"], owner)          # the Windows PC is online, and must not matter
    assert e.value.code == "host_mismatch"
    with tx() as c:
        assert c.execute("SELECT count(*) AS n FROM runtime WHERE profile_id = %s", (p["id"],)).fetchone()["n"] == 0
    # The matching machine opens it.
    same = shardx_ready(tx, ctx(ws, owner), home_worker_id=pc)
    assert same["target_os"] == "windows"
    assert open_(tx, same["id"], owner)["runtime"]["worker_id"] == pc
    # The explicit override opens on the other OS, on its home machine.
    drift = shardx_ready(tx, ctx(ws, owner), home_worker_id=mac, allow_host_drift=True)
    assert drift["target_os"] == "windows"
    assert open_(tx, drift["id"], owner)["runtime"]["worker_id"] == mac


@pytest.mark.db
def test_a_queued_open_obeys_the_host_lock_when_the_tick_places_it(tx, database):
    """The scheduler tick places what request_open queued: same rule, same columns."""
    ws = database["workspace_id"]
    owner = operator(tx, ws)
    mac = with_shardx(tx, desktop(tx, owner))
    p = shardx_ready(tx, ctx(ws, owner), home_worker_id=mac)
    with tx() as c:  # the machine is busy: the open waits
        c.execute("UPDATE worker SET capacity_slots = 0 WHERE id = %s", (mac,))
    queued = open_(tx, p["id"], owner)
    assert queued["runtime"] is None and queued["queued"] is not None
    with tx() as c:  # ... and meanwhile the profile's persona no longer fits the machine
        c.execute("UPDATE browser_profile SET target_os = 'windows' WHERE id = %s", (p["id"],))
        c.execute("UPDATE worker SET capacity_slots = 2 WHERE id = %s", (mac,))
    with tx() as c:
        placement.place_queued(c, allow_experimental=True)
        assert c.execute("SELECT count(*) AS n FROM runtime WHERE profile_id = %s", (p["id"],)).fetchone()["n"] == 0
        c.execute("UPDATE browser_profile SET target_os = 'macos' WHERE id = %s", (p["id"],))
    with tx() as c:
        placement.place_queued(c, allow_experimental=True)
        rt = c.execute("SELECT worker_id FROM runtime WHERE profile_id = %s", (p["id"],)).fetchone()
    assert rt["worker_id"] == mac


@pytest.mark.db
def test_a_server_shardx_profile_never_lands_on_a_worker_of_another_os(tx, database):
    ws = database["workspace_id"]
    worker(tx, images=("shardx_chromium",))          # the Linux server pool
    pid = ready_profile(tx, ws, SHARDX.id)           # a Windows persona, server mode
    with pytest.raises(placement.PlacementError) as e:
        open_(tx, pid, operator(tx, ws))
    assert e.value.code == "host_mismatch"
    with tx() as c:
        c.execute("UPDATE browser_profile SET target_os = 'linux' WHERE id = %s", (pid,))
    assert open_(tx, pid, operator(tx, ws))["runtime"] is not None


@pytest.mark.db
def test_roaming_opens_on_the_machine_of_the_person_who_asked(tx, database):
    """Roaming follows the person, and a window never opens on someone else's screen
    (ADR-006): the requester's machine, not the profile creator's."""
    ws = database["workspace_id"]
    a, b = operator(tx, ws), operator(tx, ws)
    a_mac, b_mac = desktop(tx, a), desktop(tx, b)
    pid = ready_profile(tx, ws, FPC.id)
    with tx() as c:
        c.execute("""UPDATE browser_profile SET runtime_mode = 'desktop', home_worker_id = %s, target_os = 'macos',
                         roaming = true, created_by = %s WHERE id = %s""", (a_mac, a, pid))
    assert open_(tx, pid, b)["runtime"]["worker_id"] == b_mac
    # Someone with no machine of this OS is told so, and nothing is queued for another person's machine.
    other = ready_profile(tx, ws, FPC.id)
    with tx() as c:
        c.execute("""UPDATE browser_profile SET runtime_mode = 'desktop', home_worker_id = %s, target_os = 'macos',
                         roaming = true, created_by = %s WHERE id = %s""", (a_mac, a, other))
    nobody = operator(tx, ws)
    desktop(tx, nobody, host_os="windows", arch="amd64")
    with pytest.raises(placement.PlacementError) as e:
        open_(tx, other, nobody)
    assert e.value.code == "no_roaming_machine"
    # The creator's second machine takes it when the first is off: the point of roaming.
    with tx() as c:
        c.execute("UPDATE worker SET last_seen_at = now() - interval '600 seconds' WHERE id = %s", (a_mac,))
    a_laptop = desktop(tx, a)
    assert open_(tx, other, a)["runtime"]["worker_id"] == a_laptop


@pytest.mark.db
def test_launch_flags_are_an_admins_decision_and_audited_with_their_value(tx, database):
    """allow_direct_egress / roaming / allow_host_drift decide where and how a profile may
    launch. A staff grant to edit config does not reach them, and the trail keeps the value."""
    ws = database["workspace_id"]
    admin_op = operator(tx, ws)
    mac = desktop(tx, admin_op)
    p = create(tx, ctx(ws, admin_op), home_worker_id=mac, engine="shardx_chromium")
    staff = operator(tx, ws)
    with tx() as c:
        c.execute("""INSERT INTO permission_grant (workspace_id, operator_id, target_kind, target_id, can_run,
                         can_edit_config, created_by) VALUES (%s, %s, 'profile', %s, true, true, %s)""",
                  (ws, staff, p["id"], admin_op))
    for flag in ("allow_host_drift", "roaming", "allow_direct_egress"):
        with pytest.raises(ServiceError) as e, tx() as c:
            profiles.update(c, ctx(ws, staff, role="staff"), p["id"], {flag: True})
        assert e.value.code == "admin_only", flag
    with tx() as c:  # the same grant still edits ordinary config
        assert profiles.update(c, ctx(ws, staff, role="staff"), p["id"], {"note": "ok"})["note"] == "ok"
        assert profiles.update(c, ctx(ws, admin_op), p["id"], {"allow_host_drift": True})["allow_host_drift"] is True
        logged = c.execute("""SELECT details FROM audit_event WHERE action = 'profile.host_drift' AND target_id = %s""",
                           (p["id"],)).fetchall()
    assert [r["details"] for r in logged] == [{"allow": True, "was": False}]
    with pytest.raises(ServiceError) as e, tx() as c:
        profiles.update(c, ctx(ws, admin_op), p["id"], {"roaming": "yes"})
    assert e.value.code == "bad_value"
    server = ready_profile(tx, ws, FPC.id)
    with pytest.raises(ServiceError) as e, tx() as c:
        profiles.update(c, ctx(ws, admin_op), server, {"roaming": True})
    assert e.value.code == "roaming_desktop_only"
    with pytest.raises(ServiceError) as e, tx() as c:
        profiles.update(c, ctx(ws, admin_op), server, {"allow_host_drift": True})
    assert e.value.code == "host_drift_shardx_only"


@pytest.mark.db
def test_desktop_machine_choice_is_explicit(tx, database):
    ws = database["workspace_id"]
    owner = operator(tx, ws)
    desktop(tx, owner)
    with pytest.raises(ServiceError) as e:
        create(tx, ctx(ws, operator(tx, ws)))
    assert e.value.code == "no_desktop_machine"
    desktop(tx, owner, host_os="windows", arch="amd64")
    with pytest.raises(ServiceError) as e:
        create(tx, ctx(ws, owner))
    assert e.value.code == "choose_machine"


@pytest.mark.db
def test_a_desktop_profile_opens_only_on_its_machine_for_its_owner(tx, database):
    ws = database["workspace_id"]
    owner, other = operator(tx, ws), operator(tx, ws)
    mac = desktop(tx, owner)
    server = worker(tx, images=("fingerprint_chromium",))
    pid = ready_profile(tx, ws, FPC.id)
    with tx() as c:
        c.execute("UPDATE browser_profile SET runtime_mode = 'desktop', home_worker_id = %s, target_os = 'macos' "
                  "WHERE id = %s", (mac, pid))
    with pytest.raises(placement.PlacementError) as e:
        open_(tx, pid, other)
    assert e.value.code == "not_home_machine"
    out = open_(tx, pid, owner)
    assert out["runtime"]["worker_id"] == mac  # never the server worker with free slots
    # A server profile never lands on a desktop machine, even with the server pool full.
    with tx() as c:
        c.execute("UPDATE worker SET capacity_slots = 0 WHERE id = %s", (server,))
    spid = ready_profile(tx, ws, FPC.id)
    queued = open_(tx, spid, operator(tx, ws))
    assert queued["runtime"] is None and queued["queued"] is not None
    with tx() as c:
        c.execute("UPDATE worker SET capacity_slots = 4 WHERE id = %s", (server,))


@pytest.mark.db
def test_a_machine_that_is_off_holds_back_only_its_own_profiles(tx, database):
    ws = database["workspace_id"]
    with tx() as c:  # only this test's requests: the server queue is fair (oldest first)
        c.execute("UPDATE runtime_request SET state = 'cancelled' WHERE state = 'queued'")
    owner = operator(tx, ws)
    off = desktop(tx, owner, fresh=False)
    pid = ready_profile(tx, ws, FPC.id)
    with tx() as c:
        c.execute("UPDATE browser_profile SET runtime_mode = 'desktop', home_worker_id = %s, target_os = 'macos' "
                  "WHERE id = %s", (off, pid))
    assert open_(tx, pid, owner)["queued"] is not None  # waits for its machine
    worker(tx, images=("fingerprint_chromium",))
    spid = ready_profile(tx, ws, FPC.id)
    placed = open_(tx, spid, operator(tx, ws))["runtime"]
    assert placed is not None and placed["worker_id"] != off  # not stuck behind it
    with tx() as c:
        c.execute("UPDATE worker SET last_seen_at = now() WHERE id = %s", (off,))
        placement.place_queued(c, allow_experimental=True)
        rt = placement.live_runtime(c, pid)
    assert rt is not None and rt["worker_id"] == off


@pytest.mark.db
def test_identity_jobs_go_to_the_home_machine_only(tx, database):
    ws = database["workspace_id"]
    owner = operator(tx, ws)
    mac = desktop(tx, owner)
    server = worker(tx, images=("fingerprint_chromium",))
    with tx() as c:
        assert initial.identity_worker(c, "fingerprint_chromium", FPC.id, True, mac) == mac
        assert initial.identity_worker(c, "fingerprint_chromium", FPC.id, True, None) != mac
        assert server  # the pool still has a server worker for server profiles


# --- engine compat -------------------------------------------------------------------


def _identity(platform: str):
    from profilehub.engines.contract import IdentityRequest

    return FingerprintChromiumProvider()._draw(
        IdentityRequest(target_os=platform, locale="en-US", timezone="America/New_York"), 1234)


def test_a_desktop_runs_only_its_own_os_and_shipped_arch():
    prov = FingerprintChromiumProvider()
    assert prov.check_compat(_identity("macos"), WorkerClass("d", "arm64", "macos")).level == "ok"
    assert prov.check_compat(_identity("windows"), WorkerClass("d", "amd64", "windows")).level == "ok"
    for ident, wc in ((_identity("windows"), WorkerClass("d", "arm64", "macos")),
                      (_identity("macos"), WorkerClass("d", "amd64", "windows")),
                      (_identity("macos"), WorkerClass("d", "amd64", "macos"))):  # no Intel macOS build
        with pytest.raises(IncompatibleWorker):
            prov.check_compat(ident, wc)


# --- native backend: processes -------------------------------------------------------


@pytest.fixture()
def native(tmp_path, monkeypatch):
    from profilehub.agent import native_backend as N
    from profilehub.agent.config import WorkerConfig

    monkeypatch.setattr(N, "host_os", lambda: "macos")
    cfg = WorkerConfig(worker_id="d-test", worker_class="desktop", arch="arm64", coordinator_url="http://x",
                       token_file=tmp_path / "t", state_dir=tmp_path / "state", backend="native",
                       executables={"fingerprint_chromium": "/nonexistent"}, deployment="dev")
    return N.NativeRuntimeBackend(cfg, coordinator=None)


def _sleeper(arg: str) -> subprocess.Popen:
    return subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)", arg])


def test_native_inspect_kill_and_remove_follow_the_os(native):
    from profilehub.agent.docker import ContainerState

    pytest.importorskip("psutil")
    name = "ph-rt-1"
    assert native.inspect(name) is ContainerState.ABSENT
    native._write_record(name, {"runtime_id": "1", "state": "created"})
    assert native.inspect(name) is ContainerState.STOPPED  # exists, not started
    proc = _sleeper(f"--user-data-dir={native.profile_dir(name)}")  # stands in for the browser
    try:
        time.sleep(0.3)
        assert native.inspect(name) is ContainerState.RUNNING
        assert native.list_managed("d-test") == [(name, "1")]
        assert native.remove(name) == "removed"
        proc.wait(timeout=10)
        assert native.inspect(name) is ContainerState.ABSENT
    finally:
        proc.kill()


def test_native_never_counts_a_stranger_or_a_reused_pid(native):
    from profilehub.agent.docker import ContainerState

    psutil = pytest.importorskip("psutil")
    name = "ph-rt-2"
    stranger = _sleeper("/somewhere/else")  # another program of the same user
    try:
        time.sleep(0.3)
        # A record whose PID now belongs to a different process (start time differs): not ours.
        native._write_record(name, {"runtime_id": "2", "state": "started", "pid": stranger.pid,
                                    "started": psutil.Process(stranger.pid).create_time() - 100})
        assert native.inspect(name) is ContainerState.STOPPED
        assert native.remove(name) == "removed"
        assert stranger.poll() is None  # never killed
    finally:
        stranger.kill()


def test_native_config_needs_an_executable_and_keeps_offscreen_to_dev(tmp_path):
    from profilehub.agent.config import WorkerConfigError, load

    tok = tmp_path / "t"
    tok.write_text("x")
    tok.chmod(0o600)

    def write(extra: str) -> Path:
        p = tmp_path / "a.toml"
        p.write_text("\n".join([
            'backend = "native"', 'worker_id = "d"', 'worker_class = "desktop"', 'arch = "arm64"',
            'coordinator_url = "https://x"', f'token_file = "{tok}"', f'state_dir = "{tmp_path}/s"',
            'deployment = "production"', "[preflight]", 'url = "https://probe.test/ip"', 'scope = "production"',
            extra]))
        p.chmod(0o600)
        return p

    with pytest.raises(WorkerConfigError):
        load(write(""))  # no [executables]
    cfg = load(write('[executables]\nfingerprint_chromium = "/x/Chromium"'))
    assert cfg.backend == "native" and cfg.images == {} and cfg.window == "normal"
    assert cfg.preflight("203.0.113.5", ["198.51.100.7"])["expect"] == {
        "egress_ip_in": ["203.0.113.5"], "egress_ip_not_in": ["198.51.100.7"]}


def test_the_runner_desktop_scan_sees_only_this_profile(tmp_path):
    pytest.importorskip("psutil")
    from profilehub.runtime import runner

    mine, other = tmp_path / "mine", tmp_path / "other"
    a, b = _sleeper(f"--user-data-dir={mine}"), _sleeper(f"--user-data-dir={other}")
    try:
        time.sleep(0.3)
        old = runner._NATIVE
        runner._NATIVE = True
        try:
            found = runner.browser_processes(mine)
        finally:
            runner._NATIVE = old
        assert a.pid in found and b.pid not in found
    finally:
        a.kill()
        b.kill()
    assert json.dumps(found)
