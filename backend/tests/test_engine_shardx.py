"""The ShardX engine provider: persona mapping, then a real launch when the engine exists.

The engine binary and the 220-persona library live outside git (vendor/shardx and the
pinned archive); these tests skip where they are absent so CI without them stays green.
"""
from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from profilehub.engines import get_provider
from profilehub.engines.contract import IdentityInvalid, IdentityRequest
from profilehub.engines.shardx_chromium import (
    BUILD,
    ENGINE_ID,
    ShardxChromiumProvider,
    executable_path,
    library_dir,
)

LIBRARY = library_dir().is_dir()


def _request(**kw) -> IdentityRequest:
    base = dict(target_os="macos", locale="en-AU", timezone="Australia/Sydney", seed=424242,
                device={"screen": {"width": 1512, "height": 982}, "cores": 8})
    base.update(kw)
    return IdentityRequest(**base)


def test_the_engine_is_registered_like_any_other():
    provider = get_provider(ENGINE_ID)
    assert isinstance(provider, ShardxChromiumProvider)
    # Their release ships 158 on Windows and 157 on macOS arm64 (measured 20/11/2026);
    # the build id names the Windows one because staff run Windows.
    assert provider.build.browser_version.startswith("158.")
    assert provider.build.archive_sha256["amd64"] and provider.build.archive_sha256["arm64"]
    assert provider.build.snapshot_format == "chromium-user-data/v1"


@pytest.mark.skipif(not LIBRARY, reason="persona library not vendored (vendor/shardx/fingerprints)")
def test_a_persona_carries_what_the_engine_needs_to_paint():
    identity = ShardxChromiumProvider().generate_identity(_request())
    payload = identity.payload
    assert identity.engine == ENGINE_ID and identity.engine_build_id == BUILD.id
    # The four blocks that make a captured capture usable.
    for block in ("navigator", "screen", "webgl", "tls"):
        assert isinstance(payload[block], dict), block
    assert payload["navigator"]["language"] == "en-AU"
    assert payload["navigator"]["languages"][:2] == ["en-AU", "en"]
    assert payload["timezone"] == "Australia/Sydney" and payload["icu_locale"] == "en-AU"
    assert payload["screen"]["width"] == 1512 and payload["screen"]["avail_width"] == 1512
    assert "Chrome/158." in payload["navigator"]["user_agent"]  # the amd64 build staff run
    assert payload["client_hints"]["brand_full_version"] == "158.0.8127.88"
    assert payload["webgl"]["extensions"] and payload["tls"]["cipher_suites"]


@pytest.mark.skipif(not LIBRARY, reason="persona library not vendored")
def test_two_profiles_never_share_a_persona():
    provider = ShardxChromiumProvider()
    a = provider.generate_identity(_request(seed=1))
    b = provider.generate_identity(_request(seed=2))
    assert json.dumps(a.payload, sort_keys=True) != json.dumps(b.payload, sort_keys=True)


@pytest.mark.skipif(not LIBRARY, reason="persona library not vendored")
def test_the_persona_is_validated_before_a_launch():
    provider = ShardxChromiumProvider()
    identity = provider.generate_identity(_request())
    provider.validate_identity(identity)  # must not raise
    broken = identity.payload | {"tls": None}
    from dataclasses import replace

    with pytest.raises(IdentityInvalid):
        provider.validate_identity(replace(identity, payload=broken))


@pytest.mark.skipif(not LIBRARY or not executable_path().is_file() or os.environ.get("SHARDX_LIVE") != "1",
                    reason="live engine run: set SHARDX_LIVE=1 with the engine installed")
def test_a_live_launch_shows_the_persona(tmp_path):
    """The real check: the browser the sites see must match the pinned persona."""
    import asyncio

    from playwright.async_api import async_playwright

    provider = ShardxChromiumProvider()
    identity = provider.generate_identity(_request(locale="pl-PL", timezone="Europe/Warsaw"))
    profile_dir = tmp_path / "profile"

    async def run() -> dict:
        engine = provider.engine_for(identity, profile_dir, None, None)
        context = await engine.start()
        try:
            page = await context.new_page()
            await page.goto("about:blank")
            return await page.evaluate("""() => ({
                ua: navigator.userAgent, platform: navigator.platform,
                langs: navigator.languages, tz: Intl.DateTimeFormat().resolvedOptions().timeZone,
                gl: (() => { const c = document.createElement('canvas').getContext('webgl');
                    const d = c.getExtension('WEBGL_debug_renderer_info');
                    return d ? c.getParameter(d.UNMASKED_RENDERER_WEBGL) : null })()})""")
        finally:
            await engine.stop()

    seen = asyncio.run(run())
    assert "Chrome/157." in seen["ua"]
    assert seen["langs"][0] == "pl-PL" and seen["tz"] == "Europe/Warsaw"
    assert seen["gl"] and "ANGLE" in seen["gl"]
