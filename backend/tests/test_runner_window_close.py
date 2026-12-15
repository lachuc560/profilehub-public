import asyncio
import json
import sqlite3
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from profilehub.engines.contract import StopResult
from profilehub.runtime import runner
from profilehub.runtime.runner import Runner, overlay_differences, restore_tabs, snapshot_tabs
from profilehub.vendor.foxprofile.browser import session


class _FakePage:
    def __init__(self, url: str = "about:blank", closed: bool = False) -> None:
        self.url = url
        self._closed = closed
        self.main_frame = object()
        self._handlers: dict[str, list] = {}
        self.goto_attempts = 0

    def is_closed(self) -> bool:
        return self._closed

    def on(self, event: str, cb) -> None:
        self._handlers.setdefault(event, []).append(cb)

    def remove_listener(self, event: str, cb) -> None:
        if event in self._handlers and cb in self._handlers[event]:
            self._handlers[event].remove(cb)

    def emit(self, event: str, *args) -> None:
        for cb in list(self._handlers.get(event, [])):
            cb(*args)

    async def goto(self, url: str, **_kwargs) -> None:
        self.goto_attempts += 1
        if self.goto_attempts == 1 and "flaky" in url:
            raise RuntimeError("transient proxy timeout")
        self.url = url

    async def bring_to_front(self) -> None:
        pass


class _FakeContext:
    def __init__(self, pages: list[_FakePage] | None = None) -> None:
        self.pages = pages or []
        self._handlers: dict[str, list] = {}

    def on(self, event: str, cb) -> None:
        self._handlers.setdefault(event, []).append(cb)

    def remove_listener(self, event: str, cb) -> None:
        if event in self._handlers and cb in self._handlers[event]:
            self._handlers[event].remove(cb)

    async def new_page(self) -> _FakePage:
        p = _FakePage()
        self.pages.append(p)
        return p


def _make_runner(tmp_path: Path, pages: list[_FakePage]) -> Runner:
    r = Runner.__new__(Runner)
    r.desktop = True
    r.state = "running"
    r.grant = None
    r.closing = asyncio.Event()
    r.closed = asyncio.Event()
    r.closed_flag = MagicMock()
    r._close_lock = asyncio.Lock()
    r.stop_result = None
    r._start_task = None
    r._remote = None
    r.restore = True
    r.spec = {"machine_id": "test-pc"}
    r.identity = SimpleNamespace(engine="aliasmode_chromium", checksum="chk-1")
    r.provider = SimpleNamespace(
        build=SimpleNamespace(id="aliasmode_chromium@159"),
        stop=AsyncMock(return_value=StopResult(clean=True, browser_exited=True, lock_files=[], detail="")),
        lock_files=lambda _d: [],
    )
    r.overlay = None
    r._last_tabs = []
    r.profile_dir = tmp_path
    r.context = SimpleNamespace(pages=pages, cookies=AsyncMock(return_value=[]))
    return r


def test_watch_browser_closed_triggers_clean_close_when_all_pages_closed(tmp_path: Path) -> None:
    async def _run() -> None:
        r = _make_runner(tmp_path, [_FakePage(closed=True)])
        r.close = AsyncMock()
        with patch("profilehub.runtime.runner.browser_processes", return_value=[]):
            await r._watch_browser_closed()
            await asyncio.sleep(0)
        r.close.assert_awaited_once_with("user_closed_window", may_be_clean=True)

    asyncio.run(_run())


def test_watch_browser_closed_waits_for_debounce_when_process_still_alive(tmp_path: Path) -> None:
    async def _run() -> None:
        r = _make_runner(tmp_path, [])
        r.close = AsyncMock()
        with patch("profilehub.runtime.runner.browser_processes", return_value=[12345]):
            await r._watch_browser_closed()
            await asyncio.sleep(0)
        r.close.assert_awaited_once_with("user_closed_window", may_be_clean=True)

    asyncio.run(_run())


def test_watch_browser_closed_does_not_close_while_page_is_open(tmp_path: Path) -> None:
    async def _run() -> None:
        r = _make_runner(tmp_path, [_FakePage(closed=False)])
        r.close = AsyncMock()
        with patch("profilehub.runtime.runner.browser_processes", return_value=[12345]):
            task = asyncio.create_task(r._watch_browser_closed())
            await asyncio.sleep(1.2)
            r.closing.set()
            await task
        r.close.assert_not_called()

    asyncio.run(_run())


def test_snapshot_tabs_saves_immediately_on_main_frame_navigation(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(runner, "TAB_SNAPSHOT_SECONDS", 60.0)
    page = _FakePage("about:blank")
    ctx = _FakeContext([page])
    saved_events: list[list[str]] = []

    async def _run() -> None:
        stop = asyncio.Event()
        ready = asyncio.Event()
        ready.set()
        task = asyncio.create_task(
            snapshot_tabs(ctx, str(tmp_path), stop, ready_event=ready, on_saved=saved_events.append)
        )
        await asyncio.sleep(0.02)
        page.url = "https://www.facebook.com/"
        page.emit("framenavigated", page.main_frame)
        await asyncio.sleep(0.02)
        page._closed = True
        stop.set()
        await task

    asyncio.run(_run())
    assert saved_events == [["https://www.facebook.com/"]]
    assert session.load(str(tmp_path)) == ["https://www.facebook.com/"]


def test_saved_tabs_priority_overlay_then_tabs_json_then_history(tmp_path: Path) -> None:
    r = _make_runner(tmp_path, [])
    assert r._saved_tabs() == []

    # 3. Chromium Default/History fallback (ignores localhost and __ph_overlay__)
    default_dir = tmp_path / "Default"
    default_dir.mkdir(parents=True)
    conn = sqlite3.connect(default_dir / "History")
    conn.execute("CREATE TABLE urls (url TEXT, hidden INTEGER, last_visit_time INTEGER)")
    conn.execute("INSERT INTO urls VALUES ('http://127.0.0.1:8080/probe', 0, 300)")
    conn.execute("INSERT INTO urls VALUES ('https://www.facebook.com/__ph_overlay__', 0, 250)")
    conn.execute("INSERT INTO urls VALUES ('https://www.facebook.com/home', 0, 200)")
    conn.execute("INSERT INTO urls VALUES ('https://example.com/old', 0, 100)")
    conn.commit()
    conn.close()
    assert r._saved_tabs() == ["https://www.facebook.com/home"]

    # 2. tabs.json overrides History
    session.save(str(tmp_path), ["https://m.facebook.com/messages"])
    assert r._saved_tabs() == ["https://m.facebook.com/messages"]

    # 1. overlay state.tabs overrides tabs.json
    r.overlay = {"format": "storage-state/v1", "state": {"tabs": ["https://www.facebook.com/profile"]}}
    assert r._saved_tabs() == ["https://www.facebook.com/profile"]


def test_h_overlay_includes_tabs_and_passes_overlay_differences(tmp_path: Path) -> None:
    async def _run() -> None:
        r = _make_runner(tmp_path, [_FakePage("https://www.facebook.com/")])
        r.token = "tok"
        r.context.storage_state = AsyncMock(return_value={"cookies": [], "origins": []})
        req = SimpleNamespace(headers={"X-PH-Token": "tok"})
        resp = await r.h_overlay(req)
        payload = json.loads(resp.text)
        assert payload["state"]["tabs"] == ["https://www.facebook.com/"]
        assert overlay_differences(payload["state"], {"cookies": [], "origins": []}) == []

    asyncio.run(_run())


def test_close_with_zero_open_pages_persists_last_tabs(tmp_path: Path) -> None:
    async def _run() -> None:
        r = _make_runner(tmp_path, [_FakePage("about:blank", closed=True)])
        r._last_tabs = ["https://www.facebook.com/"]
        with patch("profilehub.runtime.runner.browser_processes", return_value=[]):
            res = await r.close("user_closed_window", may_be_clean=True)
        assert res["clean"] is True
        assert session.load(str(tmp_path)) == ["https://www.facebook.com/"]

    asyncio.run(_run())


def test_restore_tabs_retries_once_on_transient_failure() -> None:
    async def _run() -> None:
        ctx = _FakeContext([_FakePage()])
        n = await restore_tabs(ctx, ["https://flaky.facebook.com/"])
        assert n == 1
        assert ctx.pages[0].url == "https://flaky.facebook.com/"
        assert ctx.pages[0].goto_attempts == 2

    asyncio.run(_run())


def test_worker_shutdown_running_calls_on_stop_for_all_active_runtimes() -> None:
    import uuid
    from profilehub.agent.worker import WorkerDaemon

    d = WorkerDaemon.__new__(WorkerDaemon)
    rid1, rid2 = uuid.uuid4(), uuid.uuid4()
    d.running = {rid1: object(), rid2: object()}
    stopped: list[uuid.UUID] = []
    d.on_stop = lambda rid: stopped.append(rid) or {"state": "stopped"}
    d._note = MagicMock()

    d.shutdown_running(timeout_s=5.0)
    assert set(stopped) == {rid1, rid2}


def test_worker_on_stop_commits_when_runner_lapsed_after_clean_exit() -> None:
    import threading
    import uuid
    from profilehub.agent.worker import WorkerDaemon

    d = WorkerDaemon.__new__(WorkerDaemon)
    rid = uuid.uuid4()
    h = SimpleNamespace(fenced_reason="runner_grant_lapsed")
    r = SimpleNamespace()
    d._runtime_lock = lambda _rid: threading.Lock()
    d.running = {rid: r}
    d.agent = SimpleNamespace(
        runtimes={rid: h},
        stop=MagicMock(return_value=SimpleNamespace(withheld=None, state="stopped")),
    )
    d.backend = SimpleNamespace(
        has_clean_close=lambda _h: True,
        finish=MagicMock(),
    )
    d._close_and_commit = MagicMock(return_value=7)
    d._note = MagicMock()

    res = d.on_stop(rid)
    d._close_and_commit.assert_called_once_with(r, h)
    assert res["committed_rev"] == 7
    d.backend.finish.assert_called_once_with(rid, keep_volume=False)


def test_fencing_renew_loop_skips_fencing_when_runner_already_exited() -> None:
    import threading
    from profilehub.agent.fencing import Agent

    ag = Agent.__new__(Agent)
    ag.net = SimpleNamespace(frozen=False, drop_requests=True)
    ag.backend = SimpleNamespace(has_exited=lambda _h: True)
    ag._fence = MagicMock()
    h = SimpleNamespace(
        lock=threading.Lock(),
        done=threading.Event(),
        revoked=False,
        fenced_reason=None,
        deadline=9999999999.0,
        runner_deadline=1.0,
        runner_released=False,
    )

    ag._renew_loop(h)
    ag._fence.assert_not_called()


def test_native_backend_launch_progress_and_desktop_open_progress(tmp_path: Path) -> None:
    import io
    from profilehub.agent.config import WorkerConfig
    from profilehub.agent.native_backend import Live, NativeRuntimeBackend
    from profilehub.desktop_client import EmbeddedAgentManager

    cfg = WorkerConfig(
        worker_id="w-test",
        worker_class="desktop-windows-amd64",
        arch="amd64",
        coordinator_url="http://127.0.0.1:18081",
        token_file=tmp_path / "tok",
        state_dir=tmp_path / "state",
        backend="native",
        executables={},
    )
    nb = NativeRuntimeBackend(cfg, coordinator=MagicMock())
    nb.prepare(
        "rt-1",
        {
            "engine": "aliasmode_chromium",
            "profile_id": "prof-1",
            "identity_checksum": "chk",
            "restore": {},
        },
    )
    p1 = nb.get_launch_progress("prof-1")
    assert p1 is not None
    assert p1["pct"] == 18
    assert p1["state"] == "opening"

    live = Live({"profile_id": "prof-1"})
    live.proc = SimpleNamespace(
        stdout=io.StringIO(
            'PH:OPEN_STEP {"pct": 74, "step": "preflight", "message": "Đang kiểm tra Proxy..."}\n'
            'PH:READY {"egress_ip": "1.2.3.4"}\n'
        )
    )
    nb._pump(live)
    p2 = nb.get_launch_progress("prof-1")
    assert p2 is not None
    assert p2["pct"] == 100
    assert p2["state"] == "ready"
    assert any("1.2.3.4" in line for line in p2["logs"])

    mgr = EmbeddedAgentManager(
        server_url="http://127.0.0.1:8080",
        worker_url_override=None,
        state_dir=tmp_path / "client",
        executables={},
    )
    mgr._daemon = SimpleNamespace(backend=nb)
    resp = mgr.open_progress("prof-1")
    assert resp["active"] is True
    assert resp["pct"] == 100
    assert mgr.open_progress("missing")["active"] is False
