from __future__ import annotations

import asyncio
from pathlib import Path

from profilehub.engines import ENGINE_LABELS, ENGINE_ROLES, builds, get_provider
from profilehub.engines.aliasmode_firefox import AliasmodeFirefoxProvider, chunked_env
from profilehub.engines.contract import ENGINES, IdentityRequest, WorkerClass


def test_aliasmode_firefox_is_registered() -> None:
    assert "aliasmode_firefox" in ENGINES
    assert ENGINE_LABELS["aliasmode_firefox"] == "Aliasmode Firefox 159"
    assert ENGINE_ROLES["aliasmode_firefox"] == "profiles"
    assert "aliasmode_firefox" in builds()
    assert isinstance(get_provider("aliasmode_firefox"), AliasmodeFirefoxProvider)


def test_aliasmode_firefox_identity_and_compat() -> None:
    provider = AliasmodeFirefoxProvider()
    req = IdentityRequest(
        target_os="windows",
        locale="ko-KR",
        timezone="Asia/Seoul",
        seed=123456,
        device={"screen": {"width": 1920, "height": 1080}, "cores": 8},
    )
    identity = provider.generate_identity(req)
    provider.validate_identity(identity)

    assert identity.payload["brand"] == "Firefox"
    camou = identity.payload["camou_config"]
    assert camou["timezone"] == "Asia/Seoul"
    assert camou["locale:language"] == "ko"
    assert camou["locale:region"] == "KR"
    assert camou["aliasmode:canvasSeed"] == 123456

    env = chunked_env(camou)
    assert "CAMOU_CONFIG_1" in env

    res = provider.check_compat(identity, WorkerClass(id="win-sabo", arch="amd64", host_os="windows"))
    assert res.level == "ok"

    obs = provider.expected_observation(identity)
    assert obs["timezone"] == "Asia/Seoul"
    assert obs["screen.width"] == 1920


def test_aliasmode_firefox_live_launch_and_clean_stop(monkeypatch, tmp_path: Path) -> None:
    exe = Path(
        r"D:\Download2\auto\ProfileHub-dev-handoff-2026-12-01\profilehub\.dev\engines"
        r"\aliasmode-firefox-159\extracted\aliasmode.exe"
    )
    assert exe.is_file(), f"Missing binary at {exe}"
    monkeypatch.setenv("ALIASMODE_FIREFOX_EXECUTABLE_PATH", str(exe))

    provider = AliasmodeFirefoxProvider()
    identity = provider.generate_identity(
        IdentityRequest(target_os="windows", locale="en-US", timezone="America/New_York", seed=20261205)
    )

    async def _run() -> None:
        ctx = await provider.start(identity, tmp_path / "profile", None, display="desktop-offscreen")
        try:
            page = ctx.pages[0] if ctx.pages else await ctx.new_page()
            ua = await page.evaluate("() => navigator.userAgent")
            assert "Firefox/159.0" in ua
        finally:
            stop = await provider.stop()
            assert stop.clean is True
            assert stop.browser_exited is True

    asyncio.run(_run())
