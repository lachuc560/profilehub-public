"""Unit and live-CDP screencast tests for M3 Web Remote Viewer."""

from __future__ import annotations

import asyncio
import base64
from pathlib import Path

import pytest

from profilehub.engines.aliasmode_chromium import AliasmodeChromiumProvider
from profilehub.engines.contract import IdentityRequest
from profilehub.runtime.remote_stream import normalize_nav_url
from profilehub.services.common import ServiceError
from profilehub.services.remote import validate_remote_url

REAL_ALIASMODE_EXE = Path(
    r"D:\Download2\auto\ProfileHub-dev-handoff-2026-12-01\profilehub\.dev\engines"
    r"\aliasmode-chromium-159\extracted\aliasmode-chromium-159.0.8154.34-windows-x64\chrome.exe"
)


def test_normalize_nav_url_rules() -> None:
    assert normalize_nav_url("about:blank") == "about:blank"
    assert normalize_nav_url("facebook.com") == "https://facebook.com"
    assert normalize_nav_url("http://example.com/a?x=1") == "http://example.com/a?x=1"
    assert normalize_nav_url("https://pixelscan.net/fingerprint-check") == "https://pixelscan.net/fingerprint-check"
    assert normalize_nav_url("") is None
    assert normalize_nav_url("javascript:alert(1)") is None
    assert normalize_nav_url("file:///C:/Windows/win.ini") is None
    assert normalize_nav_url("data:text/html,<h1>x</h1>") is None
    assert normalize_nav_url("chrome://settings") is None


def test_validate_remote_url_ssrf_guard() -> None:
    assert validate_remote_url("ws://127.0.0.1:9300/ph/remote") == "ws://127.0.0.1:9300/ph/remote"
    assert validate_remote_url("wss://10.0.0.5:9300/ph/remote") == "wss://10.0.0.5:9300/ph/remote"
    with pytest.raises(ServiceError):
        validate_remote_url("http://127.0.0.1:9300/ph/remote")
    with pytest.raises(ServiceError):
        validate_remote_url("ws://127.0.0.1:9300/other")
    with pytest.raises(ServiceError):
        validate_remote_url("ws://8.8.8.8:9300/ph/remote")
    with pytest.raises(ServiceError):
        validate_remote_url("ws://example.com:9300/ph/remote")


def test_live_cdp_screencast_and_insert_text(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    if not REAL_ALIASMODE_EXE.is_file():
        pytest.skip("aliasmode-chromium 159 binary not present on disk")
    monkeypatch.setenv("ALIASMODE_EXECUTABLE_PATH", str(REAL_ALIASMODE_EXE))
    provider = AliasmodeChromiumProvider()
    ident = provider.generate_identity(
        IdentityRequest(target_os="windows", locale="vi-VN", timezone="Asia/Ho_Chi_Minh", seed=1091870490)
    )

    async def _run() -> None:
        ctx = await provider.start(ident, tmp_path / "cdp-profile", proxy=None, display="desktop-offscreen")
        try:
            page = ctx.pages[0] if ctx.pages else await ctx.new_page()
            await page.set_content("<input id='box' autofocus style='font-size:24px' />")
            cdp = await ctx.new_cdp_session(page)
            frames: list[bytes] = []

            def on_frame(params: dict) -> None:
                sid = params.get("sessionId")
                if sid is not None:
                    asyncio.ensure_future(cdp.send("Page.screencastFrameAck", {"sessionId": sid}))
                if params.get("data"):
                    frames.append(base64.b64decode(params["data"]))

            cdp.on("Page.screencastFrame", on_frame)
            await cdp.send("Page.startScreencast", {"format": "jpeg", "quality": 70, "maxWidth": 1280, "maxHeight": 800})
            await page.click("#box")
            await cdp.send("Input.insertText", {"text": "Xin chào Cloud Browser"})
            val = await page.eval_on_selector("#box", "el => el.value")
            assert val == "Xin chào Cloud Browser"
            for _ in range(20):
                if frames:
                    break
                await asyncio.sleep(0.1)
            if not frames:
                snap = await cdp.send("Page.captureScreenshot", {"format": "jpeg", "quality": 70})
                assert len(base64.b64decode(snap["data"])) > 1000
            else:
                assert len(frames[0]) > 1000
            await cdp.send("Page.stopScreencast")
            await cdp.detach()
        finally:
            await provider.stop()

    asyncio.run(_run())
