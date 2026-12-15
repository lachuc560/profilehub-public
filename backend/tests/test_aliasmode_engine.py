"""Unit and live-binary tests for the Aliasmode Chromium 159 provider."""

from __future__ import annotations

import asyncio
import os
from pathlib import Path

import pytest

from profilehub.agent.native_backend import executable_version
from profilehub.engines import ENGINE_LABELS, ENGINE_ROLES, builds, devices, get_provider
from profilehub.engines.aliasmode_chromium import (
    BROWSER_VERSION,
    BUILD,
    ENGINE_ID,
    AliasmodeChromiumProvider,
    build_args,
)
from profilehub.engines.contract import (
    ENGINES,
    Capability,
    Geolocation,
    Identity,
    IdentityInvalid,
    IdentityRequest,
    IncompatibleWorker,
    ProxyConfig,
    WorkerClass,
)
from profilehub.services import fingerprints

REAL_ALIASMODE_EXE = Path(
    r"D:\Download2\auto\ProfileHub-dev-handoff-2026-12-01\profilehub\.dev\engines"
    r"\aliasmode-chromium-159\extracted\aliasmode-chromium-159.0.8154.34-windows-x64\chrome.exe"
)


def test_registry_includes_aliasmode() -> None:
    assert ENGINE_ID in ENGINES
    assert ENGINE_LABELS[ENGINE_ID] == "Aliasmode Chromium 159"
    assert ENGINE_ROLES[ENGINE_ID] == "profiles"
    assert isinstance(get_provider(ENGINE_ID), AliasmodeChromiumProvider)
    assert builds()[ENGINE_ID] == BUILD


def test_generate_identity_deterministic_and_valid() -> None:
    provider = AliasmodeChromiumProvider()
    req = IdentityRequest(
        target_os="windows",
        locale="vi-VN",
        timezone="Asia/Ho_Chi_Minh",
        geolocation=Geolocation(21.0285, 105.8542, 30.0),
        seed=1091870490,
        device={"kind": "office", "screen": {"width": 1920, "height": 1080}, "cores": 8},
    )
    id1 = provider.generate_identity(req)
    id2 = provider.generate_identity(req)
    assert id1.canonical() == id2.canonical()
    assert id1.checksum == id2.checksum
    assert id1.payload["seed"] == 1091870490
    assert id1.payload["screen"] == {"width": 1920, "height": 1080}
    assert provider.display_geometry(id1) == (1920, 1080)
    obs = provider.expected_observation(id1)
    assert obs["platform"] == "Win32"
    assert obs["timezone"] == "Asia/Ho_Chi_Minh"
    assert obs["language"] == "vi-VN"
    assert obs["screen.width"] == 1920
    assert "hardwareConcurrency" not in obs


def test_validate_identity_rejects_bad_records() -> None:
    provider = AliasmodeChromiumProvider()
    good = provider.generate_identity(
        IdentityRequest(target_os="windows", locale="vi-VN", timezone="Asia/Ho_Chi_Minh", seed=42)
    )
    with pytest.raises(IdentityInvalid):
        provider.validate_identity(
            Identity(
                engine="fingerprint_chromium",
                engine_build_id=good.engine_build_id,
                config_schema_version=good.config_schema_version,
                target_os=good.target_os,
                locale=good.locale,
                timezone=good.timezone,
                geolocation=None,
                payload=good.payload,
            )
        )
    with pytest.raises(IdentityInvalid):
        provider.validate_identity(
            Identity(
                engine=ENGINE_ID,
                engine_build_id=good.engine_build_id,
                config_schema_version=good.config_schema_version,
                target_os=good.target_os,
                locale=good.locale,
                timezone=good.timezone,
                geolocation=None,
                payload={**good.payload, "seed": True},
            )
        )
    with pytest.raises(IdentityInvalid):
        provider.validate_identity(
            Identity(
                engine=ENGINE_ID,
                engine_build_id=good.engine_build_id,
                config_schema_version=good.config_schema_version,
                target_os=good.target_os,
                locale=good.locale,
                timezone=good.timezone,
                geolocation=None,
                payload={**good.payload, "platform": "linux"},
            )
        )


def test_check_compat_rules() -> None:
    provider = AliasmodeChromiumProvider()
    win_id = provider.generate_identity(
        IdentityRequest(target_os="windows", locale="vi-VN", timezone="Asia/Ho_Chi_Minh", seed=123)
    )
    assert provider.check_compat(win_id, WorkerClass("w1", "amd64", "windows")).level == "ok"
    assert provider.check_compat(win_id, WorkerClass("w2", "amd64", "linux")).level == "ok"
    with pytest.raises(IncompatibleWorker):
        provider.check_compat(win_id, WorkerClass("w3", "arm64", "macos"))
    with pytest.raises(IncompatibleWorker):
        provider.check_compat(win_id, WorkerClass("w4", "arm64", "linux"))


def test_build_args_proxy_and_headless() -> None:
    provider = AliasmodeChromiumProvider()
    ident = provider.generate_identity(
        IdentityRequest(target_os="windows", locale="vi-VN", timezone="Asia/Ho_Chi_Minh", seed=1091870490)
    )
    direct = build_args(ident, proxy_url=None, headless=False)
    assert "--fingerprint=1091870490" in direct
    assert "--fingerprint-platform=windows" in direct
    assert "--fingerprint-locale=vi-VN" in direct
    assert "--fingerprint-timezone=Asia/Ho_Chi_Minh" in direct
    assert "--fingerprint-webrtc-udp=direct" in direct
    assert "--start-maximized" in direct

    proxied = build_args(ident, proxy_url="http://127.0.0.1:9999", headless=True)
    assert "--fingerprint-webrtc-udp=block" in proxied
    assert "--proxy-server=http://127.0.0.1:9999" in proxied
    assert any(a.startswith("--window-size=") for a in proxied)


def test_devices_and_fingerprint_summary() -> None:
    dev = devices.draw(ENGINE_ID, "windows")
    norm = devices.normalize(ENGINE_ID, "windows", dev)
    assert norm["gpu"] is None
    assert norm["os_version"] is None
    provider = AliasmodeChromiumProvider()
    ident = provider.generate_identity(
        IdentityRequest(target_os="windows", locale="vi-VN", timezone="Asia/Ho_Chi_Minh", seed=999, device=norm)
    )
    assert devices.mismatch(norm, ident) is None
    summary = fingerprints.summary(ident.canonical(), BROWSER_VERSION)
    assert summary["engine"] == ENGINE_ID
    assert summary["seed"] == 999
    assert "Chrome/159." in summary["user_agent"]
    assert Capability.WEBRTC_BLOCK in provider.capabilities()


def test_executable_version_on_real_binary() -> None:
    if not REAL_ALIASMODE_EXE.is_file():
        pytest.skip("aliasmode-chromium 159 binary not present on disk")
    assert executable_version(REAL_ALIASMODE_EXE) == BROWSER_VERSION


def test_live_launch_and_clean_stop(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    if not REAL_ALIASMODE_EXE.is_file():
        pytest.skip("aliasmode-chromium 159 binary not present on disk")
    monkeypatch.setenv("ALIASMODE_EXECUTABLE_PATH", str(REAL_ALIASMODE_EXE))
    provider = AliasmodeChromiumProvider()
    ident = provider.generate_identity(
        IdentityRequest(target_os="windows", locale="vi-VN", timezone="Asia/Ho_Chi_Minh", seed=1091870490)
    )
    profile_dir = tmp_path / "am-profile"

    async def _run() -> None:
        ctx = await provider.start(ident, profile_dir, proxy=None, display="desktop")
        try:
            page = ctx.pages[0] if ctx.pages else await ctx.new_page()
            await page.goto("about:blank", wait_until="domcontentloaded", timeout=15000)
            wd = await page.evaluate("() => navigator.webdriver")
            assert wd is False
        finally:
            res = await provider.stop()
            assert res.clean is True
            assert res.browser_exited is True

    asyncio.run(_run())
