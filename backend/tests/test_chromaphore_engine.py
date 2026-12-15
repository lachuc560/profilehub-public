from __future__ import annotations

import asyncio
from pathlib import Path

from profilehub.engines import ENGINE_LABELS, ENGINE_ROLES, builds, get_provider
from profilehub.engines.chromaphore_chromium import ChromaphoreChromiumProvider, build_args
from profilehub.engines.contract import ENGINES, IdentityRequest, WorkerClass


def test_chromaphore_is_registered() -> None:
    assert "chromaphore_chromium" in ENGINES
    assert ENGINE_LABELS["chromaphore_chromium"] == "Chromaphore Chromium 158"
    assert ENGINE_ROLES["chromaphore_chromium"] == "profiles"
    assert "chromaphore_chromium" in builds()
    assert isinstance(get_provider("chromaphore_chromium"), ChromaphoreChromiumProvider)


def test_chromaphore_identity_compat_and_args() -> None:
    provider = ChromaphoreChromiumProvider()
    req = IdentityRequest(
        target_os="windows",
        locale="ko-KR",
        timezone="Asia/Seoul",
        seed=20261205,
        device={"screen": {"width": 1920, "height": 1080}},
    )
    identity = provider.generate_identity(req)
    provider.validate_identity(identity)

    args = build_args(identity, proxy_url="http://127.0.0.1:9999", headless="offscreen")
    assert "--fingerprint-seed=20261205" in args
    assert "--fingerprint-timezone=Asia/Seoul" in args
    assert "--fingerprint-accept-language=ko-KR" in args
    assert "--proxy-server=http://127.0.0.1:9999" in args

    res = provider.check_compat(identity, WorkerClass(id="win-sabo", arch="amd64", host_os="windows"))
    assert res.level == "ok"


def test_chromaphore_live_launch_and_clean_stop(monkeypatch, tmp_path: Path) -> None:
    exe = Path(
        r"D:\Download2\auto\ProfileHub-dev-handoff-2026-12-01\profilehub\.dev\engines"
        r"\chromaphore-158\extracted\chrome.exe"
    )
    assert exe.is_file(), f"Missing binary at {exe}"
    monkeypatch.setenv("CHROMAPHORE_EXECUTABLE_PATH", str(exe))

    provider = ChromaphoreChromiumProvider()
    identity = provider.generate_identity(
        IdentityRequest(target_os="windows", locale="en-US", timezone="America/New_York", seed=20261205)
    )

    async def _run() -> None:
        ctx = await provider.start(identity, tmp_path / "profile", None, display="desktop-offscreen")
        try:
            page = ctx.pages[0] if ctx.pages else await ctx.new_page()
            ua = await page.evaluate("() => navigator.userAgent")
            assert "Chrome/158." in ua
        finally:
            stop = await provider.stop()
            assert stop.clean is True
            assert stop.browser_exited is True

    asyncio.run(_run())
