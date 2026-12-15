"""Runner grant and deadman rules (REVIEW_V4_FOLLOWUP V4-01), no browser needed."""

from __future__ import annotations

import asyncio
import contextlib
import io
import json
import os
import signal
import threading
import time
from types import SimpleNamespace

import pytest

from profilehub.runtime import runner as R
from profilehub.runtime.grant import GrantError, GrantState

PROXY_EXIT = "203.0.113.7"  # the proxy's exit as the probe reports it
PREFLIGHT = {"url": "https://probe.test/ip", "expect": {"egress_ip_in": [PROXY_EXIT]}}


class Clock:
    def __init__(self, t: float) -> None:
        self.t = t

    def __call__(self) -> float:
        return self.t


def grant(seq=1, deadline=108.0, runtime_id="rt-1", boot_id="boot-1", max_valid_s=12):
    return {"sequence": seq, "deadline": deadline, "runtime_id": runtime_id, "boot_id": boot_id,
            "max_valid_s": max_valid_s}


def test_a_delayed_initial_grant_keeps_its_absolute_deadline():
    # The agent sealed the grant at t=100 for t=108; it reaches the runner at t=105.
    clock = Clock(105.0)
    g = GrantState("rt-1", "boot-1", clock)
    g.accept(grant())
    assert g.deadline == 108.0 and g.remaining() == 3.0  # not 105 + 8


def test_once_lapsed_nothing_revives_the_grant():
    clock = Clock(100.0)
    g = GrantState("rt-1", "boot-1", clock)
    g.accept(grant(deadline=108.0))
    clock.t = 108.0
    with pytest.raises(GrantError) as e:
        g.accept(grant(seq=2, deadline=120.0))
    assert e.value.code == "expired" and g.deadline == 108.0
    clock.t = 107.0  # even if a clock read went backwards, the latch holds
    assert g.expired()


@pytest.mark.parametrize("payload,code", [
    (grant(runtime_id="rt-2"), "wrong_runtime"),
    (grant(boot_id="boot-2"), "wrong_boot"),
    (grant(deadline=99.0), "expired_on_arrival"),
    (grant(deadline=200.0), "too_far"),
    (grant(seq=True), "bad_input"),
    (grant(deadline=float("nan")), "bad_input"),
    (grant(deadline="108"), "bad_input"),
    (grant(max_valid_s=0), "bad_input"),
    ({"sequence": 1}, "bad_input"),
    ("not a dict", "bad_input"),
])
def test_grants_are_bound_finite_and_bounded(payload, code):
    g = GrantState("rt-1", "boot-1", Clock(100.0))
    with pytest.raises(GrantError) as e:
        g.accept(payload)
    assert e.value.code == code and g.deadline is None


def test_sequences_only_move_forward():
    g = GrantState("rt-1", "boot-1", Clock(100.0))
    g.accept(grant(seq=2))
    with pytest.raises(GrantError) as e:
        g.accept(grant(seq=2, deadline=109.0))
    assert e.value.code == "stale_sequence" and g.deadline == 108.0


# --- the runner itself with a fake engine provider ---------------------------------------


class FakePage:
    """The preflight's page: about:blank, then the in-page fetch (runner.PROBE_FETCH_JS),
    answered from the context's probe_* settings; request/response events fire as a browser would."""

    def __init__(self, ctx) -> None:
        self.ctx = ctx
        self.handlers: dict[str, list] = {"request": [], "response": []}

    async def goto(self, url, **_kw):
        return None

    def on(self, event, fn):
        self.handlers.setdefault(event, []).append(fn)

    def remove_listener(self, event, fn):
        self.handlers[event].remove(fn)

    async def evaluate(self, _script, arg):
        c = self.ctx
        for url, status in c.probe_hops or [[arg["url"], c.probe_status]]:
            for fn in self.handlers["request"]:
                fn(SimpleNamespace(url=url))
            for fn in self.handlers["response"]:
                fn(SimpleNamespace(url=url, status=status))
        if c.goto_error:
            return {"error": c.goto_error}
        return {"status": c.probe_status, "type": c.probe_type, "url": c.probe_url or arg["url"],
                "redirected": c.probe_redirected, "body": json.dumps({"ip": c.egress_ip})}

    async def close(self):
        pass


class FakeContext:
    def __init__(self) -> None:
        self.pages: list = []
        self.goto_error: str | None = None  # the fetch fails (proxy down, bad auth)
        self.egress_ip, self.probe_status = PROXY_EXIT, 200  # what the probe reports
        self.probe_type, self.probe_url, self.probe_redirected = "cors", None, False
        self.probe_hops: list | None = None  # [[url, status], ...] the page saw; default: the probe alone

    def on(self, *_a):
        pass

    async def new_page(self):
        return FakePage(self)


class FakeProvider:
    """start() modes: 'sleep' (cancellable), 'gate' (waits for release), 'shield'
    (keeps launching after cancellation unless stopped), 'stubborn' (ignores
    cancellation), 'now' (returns at once)."""

    build = SimpleNamespace(id="fake@1", snapshot_format="fake/v1")

    def __init__(self, start_s: float) -> None:
        self.start_s, self.stops, self.started = start_s, 0, False
        self.mode = "sleep"
        self.events: list[str] = []
        self.entered = threading.Event()
        self.stopped = False
        self.late_context_created = False
        self.context: FakeContext | None = None
        self.release_stubborn = False

    def validate_identity(self, _identity) -> None:
        pass

    def check_compat(self, _identity, _worker):
        return None

    def display_geometry(self, _identity):
        return 1280, 720

    async def _create_late(self):
        await asyncio.sleep(0.3)
        if not self.stopped:  # the provider contract: nothing spawns once stop() has run
            self.late_context_created = True
        return FakeContext()

    def reset_web_storage(self, _d):
        return []

    def web_storage_origins(self, _d):
        return set()

    async def start(self, *_a, **_kw):
        self.entered.set()
        self.events.append("start_entered")
        try:
            if self.mode == "sleep":
                await asyncio.sleep(self.start_s)
            elif self.mode == "shield":
                self.context = await asyncio.shield(self._create_late())
            elif self.mode == "stubborn":
                while True:
                    try:
                        await asyncio.sleep(10)
                    except asyncio.CancelledError:
                        if self.release_stubborn:
                            raise
                        self.events.append("ignored_cancel")
        except asyncio.CancelledError:
            self.events.append("start_cancelled")
            raise
        self.started = True
        self.events.append("browser_created")
        self.context = FakeContext()
        return self.context

    async def stop(self):
        self.stops += 1
        self.stopped = True
        self.events.append("provider_stop")
        return SimpleNamespace(clean=True, browser_exited=True, lock_files=[], detail="")

    def lock_files(self, _d):
        return []

    def diagnostics(self):
        return {}


@pytest.fixture
def fake_runner(monkeypatch, tmp_path):
    provider = FakeProvider(start_s=30.0)
    monkeypatch.setattr(R, "get_provider", lambda _engine: provider)
    monkeypatch.setattr(R, "Identity", SimpleNamespace(from_canonical=lambda _c: SimpleNamespace(
        engine="fake", checksum="c", geolocation=None)))
    monkeypatch.setattr(R, "kernel_boot_id", lambda: "boot-T")
    monkeypatch.setenv("PH_SCREEN", "1280x720")
    said: list[tuple[str, dict]] = []

    def record(tag, payload=None):
        said.append((tag, payload))
        provider.events.append(tag)

    monkeypatch.setattr(R, "say", record)

    def make(valid_for: float, mode: str = "managed", with_grant: bool = True, **extra) -> R.Runner:
        spec = {"identity": {}, "profile_dir": str(tmp_path / "profile"), "control_port": 0,
                "control_host": "127.0.0.1", "restore_tabs": False, "runtime_id": "rt-T", "mode": mode,
                "profile_id": "p-T", "fencing_token": 7, **extra}
        if mode == "managed" and "preflight" not in extra:
            spec["preflight"] = PREFLIGHT
        spec = {k: v for k, v in spec.items() if v is not None}
        if with_grant:
            spec["grant"] = grant(deadline=R.GrantState("x", "y").clock() + valid_for, runtime_id="rt-T",
                                  boot_id="boot-T", max_valid_s=30)
        (tmp_path / "profile").mkdir(exist_ok=True)
        return R.Runner(spec)

    return SimpleNamespace(make=make, provider=provider, said=said, marker=tmp_path / "profile" / R.CLEAN_MARKER)


def test_a_managed_launch_needs_a_grant(fake_runner, monkeypatch):
    with pytest.raises(GrantError) as e:
        fake_runner.make(5, with_grant=False)
    assert e.value.code == "missing"
    with pytest.raises(GrantError) as e:  # outside DEV there is no unmanaged launch (REVIEW_V6 §5)
        fake_runner.make(5, mode="unmanaged_spike", with_grant=False)
    assert e.value.code == "unmanaged_outside_dev"
    monkeypatch.setenv("PH_DEPLOYMENT", "dev")
    assert fake_runner.make(5, mode="unmanaged_spike", with_grant=False).grant is None


def test_the_deadman_stops_a_browser_start_that_outlives_the_grant(fake_runner):
    runner = fake_runner.make(valid_for=1.0)
    t0 = time.monotonic()
    code = asyncio.run(runner.run())
    took = time.monotonic() - t0
    assert code == 3 and took < 3.0  # the 30 s start was cancelled at the deadline
    assert not fake_runner.provider.started and fake_runner.provider.stops >= 1
    assert runner.stop_result["reason"] == "deadman" and runner.stop_result["clean"] is False
    assert any(tag == "DEADMAN" and p["state"] == "starting" for tag, p in fake_runner.said)


def test_the_hard_watchdog_exits_when_the_event_loop_cannot(fake_runner, monkeypatch):
    runner = fake_runner.make(valid_for=0.5)
    exits: list[int] = []
    done = threading.Event()

    def fake_exit(code):
        exits.append(code)
        done.set()
        raise SystemExit(code)

    monkeypatch.setattr(R.os, "_exit", fake_exit)
    t = threading.Thread(target=lambda: _swallow(runner.hard_watchdog), daemon=True)
    t.start()  # nothing else runs: as if the event loop were stuck
    assert done.wait(5)
    assert exits == [5]
    assert runner.grant.remaining() <= -R.HARD_WATCHDOG_GRACE_S + 0.3


def _swallow(fn):
    try:
        fn()
    except SystemExit:
        pass


# --- REVIEW_V5 V5-01: one close barrier for every path ------------------------------------


async def _run_until_start_entered(runner, provider):
    task = asyncio.ensure_future(runner.run())
    while not provider.entered.is_set():
        await asyncio.sleep(0.01)
    return task


@pytest.mark.parametrize("path", ["http_close", "sigterm"])
def test_a_close_during_startup_waits_for_it_and_never_writes_a_receipt(fake_runner, path):
    runner, provider = fake_runner.make(valid_for=25), fake_runner.provider
    provider.mode = "sleep"

    async def scenario():
        task = await _run_until_start_entered(runner, provider)
        if path == "http_close":
            result = await runner.close("requested")  # what /ph/close calls
        else:
            os.kill(os.getpid(), signal.SIGTERM)  # the runner's own signal handler closes
            while runner.stop_result is None:
                await asyncio.sleep(0.01)
            result = runner.stop_result
        return result, await task

    result, code = asyncio.run(scenario())
    ev = provider.events
    assert result["clean"] is False and not fake_runner.marker.exists()
    assert ev.index("start_cancelled") < ev.index("provider_stop") < ev.index("CLOSED")
    assert "browser_created" not in ev and "READY" not in ev and code == 3
    assert runner.context is None


def test_no_browser_appears_after_closed_even_if_the_launch_continues(fake_runner):
    runner, provider = fake_runner.make(valid_for=25), fake_runner.provider
    provider.mode = "shield"  # the launch keeps going after the runner cancels it

    async def scenario():
        task = await _run_until_start_entered(runner, provider)
        result = await runner.close("requested")
        await asyncio.sleep(0.6)  # past the moment the shielded launch would finish
        return result, await task

    result, code = asyncio.run(scenario())
    assert result["clean"] is False and not fake_runner.marker.exists()
    assert provider.late_context_created is False  # stop() ran before it could spawn
    assert runner.context is None and "READY" not in provider.events and code == 3


def test_a_startup_that_will_not_settle_ends_the_container_without_closed(fake_runner, monkeypatch):
    runner, provider = fake_runner.make(valid_for=25), fake_runner.provider
    provider.mode = "stubborn"
    monkeypatch.setattr(R, "SETTLE_TIMEOUT_S", 0.3)
    exits: list[int] = []

    def fake_exit(code):
        exits.append(code)
        raise SystemExit(code)

    monkeypatch.setattr(R.os, "_exit", fake_exit)

    seen: dict = {}

    async def scenario():
        task = await _run_until_start_entered(runner, provider)
        with pytest.raises(SystemExit):
            await runner.close("requested")
        # What a real os._exit(6) would leave: the state at this instant.
        seen.update(events=list(provider.events), stop_result=runner.stop_result, marker=fake_runner.marker.exists())
        provider.release_stubborn = True  # only so the test's event loop can shut down
        runner.closed.set()
        task.cancel()
        runner._start_task.cancel()
        with contextlib.suppress(BaseException):
            await task

    asyncio.run(scenario())
    assert exits == [6] and "CLOSED" not in seen["events"] and not seen["marker"]
    assert seen["stop_result"] is None


def test_a_requested_close_of_a_running_runtime_is_clean_and_bound(fake_runner):
    runner, provider = fake_runner.make(valid_for=25), fake_runner.provider
    provider.mode = "now"

    async def scenario():
        task = asyncio.ensure_future(runner.run())
        while runner.state != "started":
            await asyncio.sleep(0.01)
        assert "READY" not in provider.events  # browser_started is not operational: no network yet
        runner.network_ready.set()  # the agent attached the network (/ph/network)
        while runner.state != "running":
            await asyncio.sleep(0.01)
        result = await runner.close("requested")
        return result, await task

    result, code = asyncio.run(scenario())
    receipt = json.loads(fake_runner.marker.read_text())
    assert result["clean"] is True and code == 0
    assert {k: receipt[k] for k in ("runtime_id", "profile_id", "fencing_token", "boot_id", "receipt_version")} == \
        {"runtime_id": "rt-T", "profile_id": "p-T", "fencing_token": 7, "boot_id": "boot-T", "receipt_version": 1}
    assert provider.events.index("STARTED") < provider.events.index("READY")


def test_a_wrong_display_refuses_the_launch(fake_runner, monkeypatch):
    monkeypatch.setenv("PH_SCREEN", "1920x1080")
    runner, provider = fake_runner.make(valid_for=25), fake_runner.provider
    provider.mode = "now"
    assert asyncio.run(runner.run()) == 2
    failed = [p for t, p in fake_runner.said if t == "LAUNCH_FAILED"]
    assert failed and failed[0]["code"] == "display_mismatch" and "browser_created" not in provider.events


def _through_the_gate(runner, provider, **probe):
    async def scenario():
        task = asyncio.ensure_future(runner.run())
        while runner.state != "started":
            await asyncio.sleep(0.01)
        for k, v in probe.items():
            setattr(provider.context, k, v)
        runner.network_ready.set()
        return await task

    return asyncio.run(scenario())


@pytest.mark.parametrize("probe,reason", [
    ({"goto_error": "net::ERR_TUNNEL_CONNECTION_FAILED"}, "probe_error"),  # proxy down / bad auth
    ({"probe_status": 407}, "probe_status"),
    ({"egress_ip": "198.51.100.9"}, "egress_unexpected"),  # not the proxy's exit
    ({"egress_ip": "not-an-ip"}, "probe_body"),
    # REVIEW_V7 V7-01: a redirect is never accepted, whatever the final answer.
    ({"probe_type": "opaqueredirect", "probe_status": 0,
      "probe_hops": [["https://probe.test/ip", 302]]}, "probe_redirect"),
    ({"probe_redirected": True, "probe_url": "https://other.test/ip",
      "probe_hops": [["https://probe.test/ip", 302], ["https://other.test/ip", 200]]}, "probe_redirect"),
    ({"probe_url": "http://probe.test/ip"}, "probe_url_mismatch"),
    ({"probe_hops": [["https://probe.test/ip", 200], ["http://probe.test/track", 200]]}, "probe_extra_request"),
])
def test_a_failed_proxy_preflight_never_reaches_ready(fake_runner, probe, reason):
    runner, provider = fake_runner.make(valid_for=25), fake_runner.provider
    provider.mode = "now"
    assert _through_the_gate(runner, provider, **probe) == 2
    failed = [p for t, p in fake_runner.said if t == "LAUNCH_FAILED"]
    assert failed[0]["code"] == "proxy_preflight_failed" and json.loads(failed[0]["message"])["reason"] == reason
    assert "READY" not in provider.events
    assert runner.stop_result["clean"] is False and not fake_runner.marker.exists()


def test_the_preflight_reports_the_egress_it_saw(fake_runner):
    runner, provider = fake_runner.make(valid_for=25), fake_runner.provider
    provider.mode = "now"

    async def scenario():
        task = asyncio.ensure_future(runner.run())
        while runner.state != "started":
            await asyncio.sleep(0.01)
        runner.network_ready.set()
        while runner.state != "running":
            await asyncio.sleep(0.01)
        await runner.close("requested")
        return await task

    asyncio.run(scenario())
    ready = [p for t, p in fake_runner.said if t == "READY"]
    assert ready and ready[0]["preflight"]["ok"] and ready[0]["preflight"]["egress_ip"] == PROXY_EXIT


@pytest.mark.parametrize("preflight,code", [
    (None, "preflight_required"),
    ({"url": "http://probe.test/ip", "expect": {"egress_ip_in": [PROXY_EXIT]}}, "preflight_not_https"),
    ({"url": "https://probe.test/ip"}, "preflight_no_expectation"),
    ({"url": "http://site.test/ip", "scope": "dev_fixture", "expect": {"egress_ip_in": [PROXY_EXIT]}},
     "preflight_dev_fixture_outside_dev"),
])
def test_a_managed_spec_without_a_valid_probe_never_starts_a_browser(fake_runner, monkeypatch, preflight, code):
    """Refused while reading the spec: no browser, no STARTED, no READY."""
    spec = {"identity": {}, "profile_dir": "/nonexistent", "control_port": 0, "runtime_id": "rt-T",
            "grant": grant(deadline=R.GrantState("x", "y").clock() + 20, runtime_id="rt-T", boot_id="boot-T",
                           max_valid_s=30)}
    if preflight is not None:
        spec["preflight"] = preflight
    monkeypatch.setattr(R.sys, "stdin", io.StringIO(json.dumps(spec) + "\n"))
    assert R.main() == 2
    failed = [p for t, p in fake_runner.said if t == "LAUNCH_FAILED"]
    assert failed == [{"code": code, "message": failed[0]["message"]}]
    assert "start_entered" not in fake_runner.provider.events and "STARTED" not in fake_runner.provider.events


# --- REVIEW_V5 V5-04: the overlay is verified after it is applied ------------------------


def _state(ls=None, dbs=None, cookies=None, origin="http://a.test"):
    o = {"origin": origin, "localStorage": [{"name": k, "value": v} for k, v in (ls or {}).items()],
         "indexedDB": [{"name": n, "version": 1, "stores": [{"name": "kv", "records": [{"key": k, "value": v} for k, v in recs.items()]}]}
                       for n, recs in (dbs or {}).items()]}
    return {"cookies": cookies or [], "origins": [o] if (ls or dbs) else []}


def test_overlay_verification_catches_what_was_not_deleted():
    want = _state(ls={"a": "1"}, dbs={"keep": {"k": "v"}})
    assert R.overlay_differences(want, _state(ls={"a": "1"}, dbs={"keep": {"k": "v"}})) == []
    still = R.overlay_differences(want, _state(ls={"a": "1"}, dbs={"keep": {"k": "v"}, "deleted": {"x": "y"}}))
    assert still and "still present: deleted" in still[0]
    assert R.overlay_differences({"cookies": [], "origins": []}, _state(ls={"old": "1"}, origin="http://gone.test"))
    assert R.overlay_differences(want, _state(ls={"a": "1"}, dbs={"keep": {"k": "other"}}))


def test_the_idb_helper_never_treats_blocked_as_success():
    js = R.APPLY_ORIGIN_JS
    assert "onblocked = () => res()" not in js and "blocked" in js and "STEP_MS" in js


@pytest.mark.parametrize("args,role", [
    (["/opt/fpc/chrome", "--type=renderer", "--lang=en-US"], "renderer"),
    (["/opt/camoufox/camoufox-bin", "-contentproc", "-ipcHandle", "4", "tab"], "contentproc:tab"),
    (["/opt/camoufox/camoufox-bin", "-no-remote", "-profile", "/run/ph/profile"], "main"),
    ([], "?"),
])
def test_sandbox_report_names_the_process_role(args, role):
    assert R._process_role(args) == role
