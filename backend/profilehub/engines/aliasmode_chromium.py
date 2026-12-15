"""Aliasmode Chromium 159 provider (Experimental/Preview).

Aliasmode Chromium (built on Apostate, GPL-3.0) composes a consistent hardware
and OS persona from a single ``--fingerprint=<seed>`` using its internal
catalogue, rather than injecting per-surface random noise. Unlike
``ChromeEngine`` (which generates a ``fingerprint-chromium`` persona when
``persona=None``), this provider launches Playwright + ``ProxyBridge`` directly.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import secrets
import sys
from pathlib import Path
from random import Random
from typing import Any

from .contract import (
    TARGET_OS,
    Capability,
    CompatResult,
    EngineBuild,
    Identity,
    IdentityInvalid,
    IdentityRequest,
    IncompatibleWorker,
    ProxyConfig,
    StopResult,
    WorkerClass,
)

ENGINE_ID = "aliasmode_chromium"
BROWSER_VERSION = "159.0.8154.34"

BUILD = EngineBuild(
    engine=ENGINE_ID,
    browser_version=BROWSER_VERSION,
    archive_sha256={
        "amd64": "eb6eb8dc1f11d728f7e4546fefd3433e23e367878c203ab4f2099a41d113b9c3",
        "arm64": "03e4fb374a39159ed83cfc8248cec119ad94cc5669d3f33a3e99aa5f1da2f04c",
    },
    adapter_version="1",
    config_schema_version=1,
    snapshot_format="chromium-user-data/v1",
)

DESKTOP_ARCHES = {"windows": "amd64", "macos": "arm64"}
_DESKTOP_SUPPORTED_ARCHES: dict[str, tuple[str, ...]] = {
    "windows": ("amd64",),
    "macos": ("arm64", "amd64"),
}

SCREENS = {
    "windows": [(1920, 1080), (1536, 864), (1366, 768), (2560, 1440)],
    "macos": [(1440, 900), (1512, 982), (1728, 1117), (1920, 1080)],
    "linux": [(1920, 1080), (1366, 768), (2560, 1440)],
}

_EXCLUSIONS = (
    "Singleton*",
    "*/Cache",
    "*/Code Cache",
    "*/GPUCache",
    "*/DawnGraphiteCache",
    "*/DawnWebGPUCache",
    "ShaderCache",
    "GrShaderCache",
    "GraphiteDawnCache",
    "Crashpad",
    "BrowserMetrics*",
    "*/Service Worker/CacheStorage",
    "component_crx_cache",
    "lockfile",
)
_LOCK_FILES = ("SingletonLock", "SingletonSocket", "SingletonCookie", "lockfile")

_PLATFORM_MAP = {
    "windows": "Win32",
    "macos": "MacIntel",
    "linux": "Linux x86_64",
}
_UA_OS = {
    "windows": "Windows NT 10.0; Win64; x64",
    "macos": "Macintosh; Intel Mac OS X 10_15_7",
    "linux": "X11; Linux x86_64",
}


def _host_platform() -> str:
    if sys.platform == "win32":
        return "windows"
    if sys.platform == "darwin":
        return "macos"
    return "linux"


def _cross_os_ua(target_os: str, browser_version: str) -> str:
    major = (browser_version or "159").split(".")[0]
    os_part = _UA_OS.get(target_os, _UA_OS["windows"])
    return f"Mozilla/5.0 ({os_part}) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/{major}.0.0.0 Safari/537.36"


def executable_path() -> Path | None:
    """Return the configured Aliasmode Chromium executable path, if any."""
    env = os.environ.get("ALIASMODE_EXECUTABLE_PATH")
    if env:
        return Path(env).expanduser()
    return None


def _is_pos_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value > 0


def build_args(
    identity: Identity,
    *,
    proxy_url: str | None = None,
    headless: bool | str = False,
) -> list[str]:
    """Build Chromium command-line switches for an Aliasmode Chromium launch."""
    from ..vendor.foxprofile.chrome_engine.engine import (
        HEADLESS_SCREEN,
        playwright_disabled_features_arg,
    )

    seed = int(identity.payload["seed"])
    # Pass the host OS to --fingerprint-platform so the binary never crashes its
    # GPU/network child processes (e.g. --fingerprint-platform=macos on Windows);
    # cross-OS navigator.platform & User-Agent are applied via Playwright/CDP below.
    host_plat = _host_platform()
    args = [
        f"--fingerprint={seed}",
        f"--fingerprint-platform={host_plat}",
        f"--fingerprint-locale={identity.locale}",
        f"--fingerprint-timezone={identity.timezone}",
        f"--fingerprint-webrtc-udp={'block' if proxy_url else 'direct'}",
        playwright_disabled_features_arg(),
    ]
    if proxy_url:
        args.append(f"--proxy-server={proxy_url}")
    args += [
        "--no-first-run",
        "--no-default-browser-check",
        "--hide-crash-restore-bubble",
        "--password-store=basic",
    ]
    if headless is True:
        w, h = HEADLESS_SCREEN
        args += [f"--window-size={w},{h}", f"--screen-info={{0,0 {w}x{h}}}"]
    elif headless == "offscreen":
        args += ["--window-position=-32000,-32000", "--window-size=1600,900"]
    else:
        args.append("--start-maximized")
    return args


class AliasmodeChromiumProvider:
    """BrowserEngineProvider implementation for Aliasmode Chromium 159."""

    engine_id = ENGINE_ID
    build = BUILD

    def __init__(self) -> None:
        self._context: Any = None
        self._playwright: Any = None
        self._bridge: Any = None
        self._profile_dir: Path | None = None
        self.warnings: list[str] = []

    def capabilities(self) -> frozenset[Capability]:
        return frozenset(
            {
                Capability.PROXY_HTTP_AUTH,
                Capability.PROXY_SOCKS5_AUTH,
                Capability.GEOLOCATION_PIN,
                Capability.WEBRTC_BLOCK,
                Capability.OVERLAY_EXPORT,
                Capability.ARCH_AMD64,
                Capability.ARCH_ARM64,
            }
        )

    def session_exclusions(self) -> tuple[str, ...]:
        return _EXCLUSIONS

    def lock_files(self, profile_dir: Path) -> list[str]:
        return [name for name in _LOCK_FILES if os.path.lexists(profile_dir / name)]

    def reset_web_storage(self, profile_dir: Path) -> list[str]:
        from .fingerprint_chromium import FingerprintChromiumProvider

        return FingerprintChromiumProvider().reset_web_storage(profile_dir)

    def web_storage_origins(self, profile_dir: Path) -> set[str]:
        from .fingerprint_chromium import FingerprintChromiumProvider

        return FingerprintChromiumProvider().web_storage_origins(profile_dir)

    # --- identity ---------------------------------------------------------

    def generate_identity(self, request: IdentityRequest) -> Identity:
        if request.target_os not in TARGET_OS:
            raise IdentityInvalid(f"unknown target OS {request.target_os!r}")
        if request.seed is not None:
            if not _is_pos_int(request.seed):
                raise IdentityInvalid("seed must be a positive integer")
            seed = int(request.seed)
        else:
            seed = secrets.randbelow(2**31 - 1) + 1

        screen_req = (request.device or {}).get("screen")
        if isinstance(screen_req, dict) and "width" in screen_req and "height" in screen_req:
            w, h = screen_req["width"], screen_req["height"]
        else:
            w, h = Random(f"screen:{seed}").choice(SCREENS[request.target_os])

        if not (_is_pos_int(w) and _is_pos_int(h)):
            raise IdentityInvalid("screen dimensions must be positive integers")

        payload: dict[str, Any] = {
            "seed": seed,
            "platform": request.target_os,
            "locale": request.locale,
            "timezone": request.timezone,
            "screen": {"width": int(w), "height": int(h)},
            "brand": "Chrome",
        }
        identity = Identity(
            engine=self.engine_id,
            engine_build_id=self.build.id,
            config_schema_version=self.build.config_schema_version,
            target_os=request.target_os,
            locale=request.locale,
            timezone=request.timezone,
            geolocation=request.geolocation,
            payload=payload,
        )
        self.validate_identity(identity)
        return identity

    def validate_identity(self, identity: Identity) -> None:
        if identity.engine != self.engine_id:
            raise IdentityInvalid(f"identity is for {identity.engine}, not {self.engine_id}")
        if identity.engine_build_id != self.build.id:
            raise IdentityInvalid(
                f"identity is pinned to {identity.engine_build_id}, this runtime is {self.build.id}"
            )
        if identity.config_schema_version != self.build.config_schema_version:
            raise IdentityInvalid(
                f"config schema v{identity.config_schema_version} needs a migration "
                f"to v{self.build.config_schema_version}"
            )
        payload = identity.payload or {}
        if not _is_pos_int(payload.get("seed")):
            raise IdentityInvalid("aliasmode seed must be a positive integer")
        if payload.get("platform") != identity.target_os:
            raise IdentityInvalid("payload platform differs from identity target OS")
        if payload.get("locale") != identity.locale:
            raise IdentityInvalid("payload locale differs from identity locale")
        if payload.get("timezone") != identity.timezone:
            raise IdentityInvalid("payload timezone differs from identity timezone")
        screen = payload.get("screen")
        if not isinstance(screen, dict) or not _is_pos_int(screen.get("width")) or not _is_pos_int(screen.get("height")):
            raise IdentityInvalid("screen size is missing or invalid")

    def check_compat(self, identity: Identity, worker: WorkerClass) -> CompatResult:
        self.validate_identity(identity)
        if worker.host_os in _DESKTOP_SUPPORTED_ARCHES:
            if worker.arch not in _DESKTOP_SUPPORTED_ARCHES[worker.host_os]:
                raise IncompatibleWorker(
                    f"aliasmode_chromium has no {worker.host_os} {worker.arch} build"
                )
            return CompatResult("ok")
        if worker.host_os == "linux":
            if worker.arch != "amd64":
                raise IncompatibleWorker(f"aliasmode_chromium has no Linux {worker.arch} build")
            return CompatResult("ok")
        raise IncompatibleWorker(f"unsupported worker host OS {worker.host_os!r}")

    def expected_observation(self, identity: Identity) -> dict[str, Any]:
        screen = identity.payload["screen"]
        expected: dict[str, Any] = {
            "platform": _PLATFORM_MAP[identity.target_os],
            "timezone": identity.timezone,
            "language": identity.locale,
            "screen.width": screen["width"],
            "screen.height": screen["height"],
        }
        if identity.geolocation:
            expected["geolocation"] = identity.geolocation.as_dict()
        return expected

    def display_geometry(self, identity: Identity) -> tuple[int, int]:
        screen = identity.payload["screen"]
        return screen["width"], screen["height"]

    # --- lifecycle --------------------------------------------------------

    async def start(
        self,
        identity: Identity,
        profile_dir: Path,
        proxy: ProxyConfig | None,
        display: str | None,
        service_workers: str = "allow",
    ) -> Any:
        from playwright.async_api import async_playwright

        from ..vendor.foxprofile.chrome_engine.engine import (
            IGNORED_DEFAULT_ARGS,
            WEBRTC_POLICY_DIRECT,
            WEBRTC_POLICY_PROXY,
            default_sandbox,
            set_webrtc_policy,
        )
        from ..vendor.foxprofile.chrome_engine.proxy_bridge import ProxyBridge, Upstream

        self.validate_identity(identity)
        exe = executable_path()
        if exe is None or not exe.is_file():
            raise IdentityInvalid(f"aliasmode_chromium executable not found: {exe}")

        profile_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        if display and not display.startswith("desktop"):
            os.environ["DISPLAY"] = display
        self._profile_dir = profile_dir
        self.warnings = []

        headless: bool | str = display is None or ("offscreen" if display == "desktop-offscreen" else False)
        try:
            if proxy is not None:
                upstream = Upstream.parse(proxy.url())
                self._bridge = await ProxyBridge(upstream).start()
            proxy_url = self._bridge.url if self._bridge else None
            set_webrtc_policy(profile_dir, WEBRTC_POLICY_PROXY if self._bridge else WEBRTC_POLICY_DIRECT)

            args = build_args(identity, proxy_url=proxy_url, headless=headless)
            cross_os = identity.target_os != _host_platform()
            target_ua = _cross_os_ua(identity.target_os, self.build.browser_version) if cross_os else None
            target_platform = _PLATFORM_MAP.get(identity.target_os) if cross_os else None

            self._playwright = await async_playwright().start()
            launch_kw: dict[str, Any] = {
                "executable_path": str(exe),
                "headless": (headless is True),
                "args": args,
                "ignore_default_args": IGNORED_DEFAULT_ARGS,
                "no_viewport": True,
                "chromium_sandbox": default_sandbox(),
                "accept_downloads": True,
                "service_workers": service_workers,
                "timeout": 60_000,
            }
            if target_ua:
                launch_kw["user_agent"] = target_ua
            self._context = await self._playwright.chromium.launch_persistent_context(
                str(profile_dir),
                **launch_kw,
            )
            if cross_os and target_ua and target_platform:
                await self._context.add_init_script(
                    f"Object.defineProperty(navigator, 'platform', {{get: () => {json.dumps(target_platform)}}});"
                )

                async def _apply_ua(pg: Any) -> None:
                    try:
                        cdp = await self._context.new_cdp_session(pg)
                        await cdp.send(
                            "Emulation.setUserAgentOverride",
                            {
                                "userAgent": target_ua,
                                "platform": target_platform,
                                "acceptLanguage": identity.locale,
                            },
                        )
                    except Exception:  # noqa: BLE001
                        pass

                for pg in list(self._context.pages):
                    await _apply_ua(pg)
                self._context.on("page", lambda pg: asyncio.create_task(_apply_ua(pg)))
            if identity.geolocation is not None:
                await self._context.set_geolocation(identity.geolocation.as_dict())
            return self._context
        except BaseException:
            await self.stop()
            raise

    async def stop(self) -> StopResult:
        closed = False
        detail = ""
        if self._context is not None:
            try:
                await self._context.close()
                closed = True
            except Exception as e:
                detail = f"{type(e).__name__}: {e}"[:300]
            self._context = None
        if self._playwright is not None:
            with contextlib.suppress(Exception):
                await self._playwright.stop()
            self._playwright = None
        if self._bridge is not None:
            with contextlib.suppress(Exception):
                await self._bridge.stop()
            self._bridge = None
        locks = self.lock_files(self._profile_dir) if self._profile_dir else []
        return StopResult(clean=closed, browser_exited=closed, lock_files=locks, detail=detail)

    def diagnostics(self) -> dict[str, Any]:
        return {"engine": self.engine_id, "build": self.build.id, "warnings": self.warnings}
