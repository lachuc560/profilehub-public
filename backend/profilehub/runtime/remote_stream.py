"""CDP screencast & input relay for M3 Web Remote Viewer (Cloud Browser).

Runs inside the profile runner process (`runtime/runner.py`) and serves:
- WebSocket `/ph/remote`: streams JPEG frames via CDP `Page.startScreencast`,
  broadcasts tab metadata, and dispatches mouse/key/IME/navigation/tab events.
- `paste_text(text)`: inserts UTF-8 text (e.g. Vault credentials / TOTP)
  into the focused element via CDP `Input.insertText`.
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import json
from typing import Any
from urllib.parse import urlsplit

from aiohttp import WSMsgType, web

SUPPORTED_REMOTE_ENGINES = ("fingerprint_chromium", "shardx_chromium", "aliasmode_chromium", "chromaphore_chromium")
_FORBIDDEN_SCHEMES = ("javascript", "file", "data", "chrome", "chrome-extension", "edge", "vbscript")


def normalize_nav_url(raw: str) -> str | None:
    """Normalize a user-entered address bar string into a safe navigation URL."""
    s = (raw or "").strip()
    if not s:
        return None
    if s.lower() == "about:blank":
        return "about:blank"
    if "://" in s:
        parts = urlsplit(s)
        scheme = parts.scheme.lower()
        if scheme not in ("http", "https") or not parts.hostname:
            return None
        return s
    head = s.split(":", 1)[0].lower()
    if ":" in s and head in _FORBIDDEN_SCHEMES:
        return None
    if any(ch.isspace() for ch in s):
        return None
    candidate = f"https://{s}"
    parts = urlsplit(candidate)
    if not parts.hostname:
        return None
    return candidate


class RemoteController:
    """Manages one active CDP screencast + input WebSocket for a live Runner."""

    def __init__(self, runner: Any) -> None:
        self._runner = runner
        self._ws: web.WebSocketResponse | None = None
        self._cdp: Any = None
        self._page: Any = None
        self._send_task: asyncio.Task | None = None
        self._nav_task: asyncio.Task | None = None
        self._fallback_task: asyncio.Task | None = None
        self._got_frame = False
        self._hooked_context = False
        self._hooked_pages: set[int] = set()
        self._lock = asyncio.Lock()

    async def handle_ws(self, request: web.Request) -> web.StreamResponse:
        ws = web.WebSocketResponse(heartbeat=20.0, max_msg_size=4 * 1024 * 1024)
        await ws.prepare(request)

        engine = self._runner.identity.engine
        if engine not in SUPPORTED_REMOTE_ENGINES:
            await self._safe_send_json(
                ws,
                {
                    "type": "error",
                    "code": "unsupported_engine",
                    "message": "Chỉ các engine Chromium hỗ trợ xem từ xa trên web.",
                },
            )
            await ws.close(code=4400, message=b"unsupported_engine")
            return ws

        if self._runner.context is None or self._runner.state != "running":
            await self._safe_send_json(
                ws,
                {
                    "type": "error",
                    "code": "not_running",
                    "message": "Trình duyệt chưa sẵn sàng.",
                },
            )
            await ws.close(code=4409, message=b"not_running")
            return ws

        async with self._lock:
            old_ws = self._ws
            self._ws = ws
            if old_ws is not None and not old_ws.closed:
                with contextlib.suppress(Exception):
                    await old_ws.close(code=4001, message=b"replaced")
            self._hook_context()
            await self._attach_page(self._active_or_first_page())

        await self._send_tabs()
        self._schedule_initial_screenshot()

        try:
            async for msg in ws:
                if msg.type == WSMsgType.TEXT:
                    try:
                        data = json.loads(msg.data)
                    except ValueError:
                        continue
                    if isinstance(data, dict):
                        await self._dispatch(data)
                elif msg.type in (WSMsgType.ERROR, WSMsgType.CLOSE):
                    break
        finally:
            async with self._lock:
                if self._ws is ws:
                    self._ws = None
                    await self._stop_screencast()
        return ws

    async def paste_text(self, text: str) -> None:
        if self._runner.context is None or self._runner.state != "running":
            raise RuntimeError("not running")
        async with self._lock:
            page = self._active_or_first_page()
            if page is None:
                page = await self._runner.context.new_page()
            if self._cdp is None or self._page is not page:
                await self._attach_page(page, start_stream=(self._ws is not None))
            assert self._cdp is not None
            await self._cdp.send("Input.insertText", {"text": text})

    async def shutdown(self) -> None:
        async with self._lock:
            ws = self._ws
            self._ws = None
            if self._fallback_task is not None:
                self._fallback_task.cancel()
                self._fallback_task = None
            if self._nav_task is not None:
                self._nav_task.cancel()
                self._nav_task = None
            if self._send_task is not None:
                self._send_task.cancel()
                self._send_task = None
            await self._stop_screencast()
            if ws is not None and not ws.closed:
                with contextlib.suppress(Exception):
                    await ws.close(code=1001, message=b"closing")

    # -- context & tab tracking --

    def _hook_context(self) -> None:
        ctx = self._runner.context
        if ctx is None or self._hooked_context:
            return
        self._hooked_context = True

        def on_page(page: Any) -> None:
            self._hook_page(page)
            if self._ws is not None and not self._ws.closed:
                asyncio.ensure_future(self._switch_to_page(page))

        ctx.on("page", on_page)
        for p in list(ctx.pages):
            self._hook_page(p)

    def _hook_page(self, page: Any) -> None:
        pid = id(page)
        if pid in self._hooked_pages:
            return
        self._hooked_pages.add(pid)

        def on_close(_p: Any = None) -> None:
            self._hooked_pages.discard(pid)
            if self._ws is not None and not self._ws.closed:
                asyncio.ensure_future(self._on_page_closed(page))

        def on_nav(_frame: Any = None) -> None:
            if self._ws is not None and not self._ws.closed:
                asyncio.ensure_future(self._send_tabs())

        page.on("close", on_close)
        page.on("framenavigated", on_nav)

    def _live_pages(self) -> list[Any]:
        ctx = self._runner.context
        if ctx is None:
            return []
        return [p for p in ctx.pages if not p.is_closed()]

    def _active_or_first_page(self) -> Any:
        pages = self._live_pages()
        if self._page is not None and self._page in pages:
            return self._page
        return pages[0] if pages else None

    async def _on_page_closed(self, closed_page: Any) -> None:
        async with self._lock:
            if self._page is closed_page:
                self._page = None
                await self._stop_screencast()
                nxt = self._active_or_first_page()
                if nxt is not None and self._ws is not None:
                    await self._attach_page(nxt)
        await self._send_tabs()

    async def _switch_to_page(self, page: Any) -> None:
        async with self._lock:
            if page.is_closed() or self._ws is None:
                return
            await self._attach_page(page)
        await self._send_tabs()
        self._schedule_initial_screenshot()

    async def _send_tabs(self) -> None:
        ws = self._ws
        if ws is None or ws.closed:
            return
        pages = self._live_pages()
        tabs: list[dict[str, Any]] = []
        active_idx = 0
        for idx, p in enumerate(pages):
            if p is self._page:
                active_idx = idx
            title = ""
            with contextlib.suppress(Exception):
                title = await p.title()
            tabs.append({"index": idx, "url": p.url or "about:blank", "title": (title or p.url or "New Tab")[:80]})
        await self._safe_send_json(ws, {"type": "tabs", "tabs": tabs, "activeIndex": active_idx})

    # -- CDP screencast --

    async def _stop_screencast(self) -> None:
        cdp = self._cdp
        self._cdp = None
        if cdp is not None:
            with contextlib.suppress(Exception):
                await cdp.send("Page.stopScreencast")
            with contextlib.suppress(Exception):
                await cdp.detach()

    async def _attach_page(self, page: Any, *, start_stream: bool = True) -> None:
        if page is None or self._runner.context is None:
            return
        await self._stop_screencast()
        self._page = page
        self._hook_page(page)
        with contextlib.suppress(Exception):
            await page.bring_to_front()
        cdp = await self._runner.context.new_cdp_session(page)
        self._cdp = cdp
        self._got_frame = False
        if not start_stream:
            return

        def on_frame(params: dict[str, Any]) -> None:
            asyncio.ensure_future(self._on_screencast_frame(cdp, params))

        cdp.on("Page.screencastFrame", on_frame)
        await cdp.send(
            "Page.startScreencast",
            {
                "format": "jpeg",
                "quality": 75,
                "maxWidth": 1440,
                "maxHeight": 900,
                "everyNthFrame": 1,
            },
        )

    def _schedule_initial_screenshot(self) -> None:
        if self._fallback_task is not None:
            self._fallback_task.cancel()

        async def _snap() -> None:
            await asyncio.sleep(0.25)
            if self._got_frame or self._cdp is None or self._ws is None or self._ws.closed:
                return
            try:
                res = await self._cdp.send("Page.captureScreenshot", {"format": "jpeg", "quality": 75})
                b64 = res.get("data")
                if b64 and not self._got_frame:
                    raw = base64.b64decode(b64)
                    self._queue_frame(raw)
            except Exception:
                pass

        self._fallback_task = asyncio.ensure_future(_snap())

    async def _on_screencast_frame(self, cdp: Any, params: dict[str, Any]) -> None:
        sid = params.get("sessionId")
        if sid is not None:
            with contextlib.suppress(Exception):
                await cdp.send("Page.screencastFrameAck", {"sessionId": sid})
        if self._ws is None or self._ws.closed or cdp is not self._cdp:
            return
        data = params.get("data")
        if not data:
            return
        self._got_frame = True
        meta = params.get("metadata") or {}
        if meta.get("deviceWidth") and meta.get("deviceHeight"):
            # Send viewport dimensions occasionally via meta if needed, or let JPEG naturalWidth/Height carry it.
            pass
        raw = base64.b64decode(data)
        self._queue_frame(raw)

    def _queue_frame(self, raw: bytes) -> None:
        ws = self._ws
        if ws is None or ws.closed:
            return
        if self._send_task is not None and not self._send_task.done():
            # Backpressure: drop intermediate frame when previous WS send is still in flight.
            return

        async def _send() -> None:
            with contextlib.suppress(Exception):
                if not ws.closed:
                    await ws.send_bytes(raw)

        self._send_task = asyncio.ensure_future(_send())

    @staticmethod
    async def _safe_send_json(ws: web.WebSocketResponse, payload: dict[str, Any]) -> None:
        with contextlib.suppress(Exception):
            if not ws.closed:
                await ws.send_json(payload)

    # -- incoming input & navigation dispatch --

    async def _dispatch(self, msg: dict[str, Any]) -> None:
        kind = msg.get("type")
        if kind == "ping":
            if self._ws is not None:
                await self._safe_send_json(self._ws, {"type": "pong"})
            return

        if kind == "navigate":
            url = normalize_nav_url(str(msg.get("url") or ""))
            if not url:
                if self._ws is not None:
                    await self._safe_send_json(
                        self._ws, {"type": "error", "code": "bad_url", "message": "URL không hợp lệ."}
                    )
                return
            self._run_nav(url)
            return

        if kind == "nav_action":
            action = msg.get("action")
            page = self._active_or_first_page()
            if page is None:
                return
            if action == "back":
                asyncio.ensure_future(self._safe_page_op(page.go_back(wait_until="domcontentloaded", timeout=15000)))
            elif action == "forward":
                asyncio.ensure_future(self._safe_page_op(page.go_forward(wait_until="domcontentloaded", timeout=15000)))
            elif action == "reload":
                asyncio.ensure_future(self._safe_page_op(page.reload(wait_until="domcontentloaded", timeout=20000)))
            return

        if kind == "tab_action":
            await self._handle_tab_action(msg)
            return

        cdp = self._cdp
        if cdp is None:
            return

        if kind == "mouse":
            await self._handle_mouse(cdp, msg)
        elif kind == "key":
            await self._handle_key(cdp, msg)
        elif kind == "text":
            text = msg.get("text")
            if isinstance(text, str) and text:
                with contextlib.suppress(Exception):
                    await cdp.send("Input.insertText", {"text": text})

    def _run_nav(self, url: str) -> None:
        page = self._active_or_first_page()
        if page is None:
            return
        if self._nav_task is not None and not self._nav_task.done():
            self._nav_task.cancel()

        async def _go() -> None:
            with contextlib.suppress(Exception):
                await page.goto(url, wait_until="domcontentloaded", timeout=30000)
            await self._send_tabs()

        self._nav_task = asyncio.ensure_future(_go())

    async def _safe_page_op(self, coro: Any) -> None:
        with contextlib.suppress(Exception):
            await coro
        await self._send_tabs()

    async def _handle_tab_action(self, msg: dict[str, Any]) -> None:
        ctx = self._runner.context
        if ctx is None:
            return
        action = msg.get("action")
        pages = self._live_pages()
        if action == "switch":
            idx = int(msg.get("index", 0))
            if 0 <= idx < len(pages):
                await self._switch_to_page(pages[idx])
        elif action == "new":
            page = await ctx.new_page()
            url = normalize_nav_url(str(msg.get("url") or "")) if msg.get("url") else None
            await self._switch_to_page(page)
            if url:
                self._run_nav(url)
        elif action == "close":
            idx = int(msg.get("index", 0))
            if 0 <= idx < len(pages):
                target = pages[idx]
                if len(pages) == 1:
                    blank = await ctx.new_page()
                    await self._switch_to_page(blank)
                with contextlib.suppress(Exception):
                    await target.close()
                await self._send_tabs()

    async def _handle_mouse(self, cdp: Any, msg: dict[str, Any]) -> None:
        ev = msg.get("event")
        x = float(msg.get("x", 0))
        y = float(msg.get("y", 0))
        modifiers = int(msg.get("modifiers", 0))
        if ev == "move":
            payload: dict[str, Any] = {
                "type": "mouseMoved",
                "x": x,
                "y": y,
                "modifiers": modifiers,
                "buttons": int(msg.get("buttons", 0)),
            }
        elif ev in ("down", "up"):
            payload = {
                "type": "mousePressed" if ev == "down" else "mouseReleased",
                "x": x,
                "y": y,
                "button": str(msg.get("button") or "left"),
                "buttons": int(msg.get("buttons", 1 if ev == "down" else 0)),
                "clickCount": int(msg.get("clickCount", 1)),
                "modifiers": modifiers,
            }
        elif ev == "wheel":
            payload = {
                "type": "mouseWheel",
                "x": x,
                "y": y,
                "deltaX": float(msg.get("deltaX", 0)),
                "deltaY": float(msg.get("deltaY", 0)),
                "modifiers": modifiers,
            }
        else:
            return
        with contextlib.suppress(Exception):
            await cdp.send("Input.dispatchMouseEvent", payload)

    async def _handle_key(self, cdp: Any, msg: dict[str, Any]) -> None:
        ev = msg.get("event")
        key = str(msg.get("key") or "")
        code = str(msg.get("code") or "")
        vk = int(msg.get("windowsVirtualKeyCode", 0))
        modifiers = int(msg.get("modifiers", 0))
        if ev == "down":
            text = ""
            if key == "Enter":
                text = "\r"
            elif len(key) == 1 and ord(key) >= 32 and not (modifiers & 2):  # not Ctrl-chord
                text = key
            payload: dict[str, Any] = {
                "type": "keyDown" if text else "rawKeyDown",
                "key": key,
                "code": code,
                "windowsVirtualKeyCode": vk,
                "nativeVirtualKeyCode": vk,
                "modifiers": modifiers,
            }
            if text:
                payload["text"] = text
                payload["unmodifiedText"] = text
        elif ev == "up":
            payload = {
                "type": "keyUp",
                "key": key,
                "code": code,
                "windowsVirtualKeyCode": vk,
                "nativeVirtualKeyCode": vk,
                "modifiers": modifiers,
            }
        else:
            return
        with contextlib.suppress(Exception):
            await cdp.send("Input.dispatchKeyEvent", payload)
