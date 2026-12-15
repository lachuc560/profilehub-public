"""Aliasmode Firefox 159 provider (Experimental/Preview, MPL-2.0).

Built on AliasMode Firefox (`aliasmode/aliasmode-firefox`), a custom C++-patched
Firefox 159 build. Drives Playwright's Firefox persistent context directly with
chunked ``CAMOU_CONFIG_n`` environment variables and ``ProxyBridge`` for
authenticated proxies on Windows/macOS/Linux.
"""

from __future__ import annotations

import contextlib
import json
import os
import secrets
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

ENGINE_ID = "aliasmode_firefox"
BROWSER_VERSION = "159.0-beta.43"
_UA_FIREFOX_VER = "159.0"

BUILD = EngineBuild(
    engine=ENGINE_ID,
    browser_version=BROWSER_VERSION,
    archive_sha256={
        "amd64": "ef1558f2ed83c635a0813c648b0910a83936b7e082001402cb65e0631c3d3543",
        "arm64": "82b4d18b68eab2f21e59fe2db3f7626d4c6a7915f41a690ff8c591e293172287",
    },
    adapter_version="1",
    config_schema_version=1,
    snapshot_format="camoufox-profile/v1",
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
    "cache2",
    "startupCache",
    "thumbnails",
    "crashes",
    "minidumps",
    "datareporting",
    "saved-telemetry-pings",
    "safebrowsing",
    "shader-cache",
    "lock",
    ".parentlock",
    "parent.lock",
)
_LOCK_FILES = ("lock",)

_PLATFORM_MAP = {
    "windows": "Win32",
    "macos": "MacIntel",
    "linux": "Linux x86_64",
}

_OSCPU_MAP = {
    "windows": "Windows NT 10.0; Win64; x64",
    "macos": "Intel Mac OS X 10.15",
    "linux": "Linux x86_64",
}

_UA_MAP = {
    "windows": f"Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:{_UA_FIREFOX_VER}) Gecko/20100101 Firefox/{_UA_FIREFOX_VER}",
    "macos": f"Mozilla/5.0 (Macintosh; Intel Mac OS X 10.15; rv:{_UA_FIREFOX_VER}) Gecko/20100101 Firefox/{_UA_FIREFOX_VER}",
    "linux": f"Mozilla/5.0 (X11; Linux x86_64; rv:{_UA_FIREFOX_VER}) Gecko/20100101 Firefox/{_UA_FIREFOX_VER}",
}


def executable_path() -> Path | None:
    """Return the configured Aliasmode Firefox executable path, if any."""
    env = os.environ.get("ALIASMODE_FIREFOX_EXECUTABLE_PATH")
    if env:
        return Path(env).expanduser()
    return None


def _is_pos_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value > 0


def chunked_env(camou_config: dict[str, Any], prefs: dict[str, Any] | None = None) -> dict[str, str]:
    """Serialize ``CAMOU_CONFIG_n`` (and optional ``CAMOU_PREFS_n``) in 2047-char ASCII chunks."""
    out: dict[str, str] = {}
    cfg_json = json.dumps(camou_config, ensure_ascii=True, separators=(",", ":"))
    for idx, start in enumerate(range(0, len(cfg_json), 2047), 1):
        out[f"CAMOU_CONFIG_{idx}"] = cfg_json[start : start + 2047]
    if prefs:
        prefs_json = json.dumps(prefs, ensure_ascii=True, separators=(",", ":"))
        for idx, start in enumerate(range(0, len(prefs_json), 2047), 1):
            out[f"CAMOU_PREFS_{idx}"] = prefs_json[start : start + 2047]
    return out


class AliasmodeFirefoxProvider:
    """BrowserEngineProvider implementation for Aliasmode Firefox 159."""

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

    @staticmethod
    def _origin_dirs(profile_dir: Path) -> list[Path]:
        base = profile_dir / "storage" / "default"
        return (
            [d for d in base.iterdir() if d.is_dir() and d.name.startswith(("http+++", "https+++"))]
            if base.is_dir()
            else []
        )

    def reset_web_storage(self, profile_dir: Path) -> list[str]:
        import shutil

        removed: list[str] = []
        for d in self._origin_dirs(profile_dir):
            for client in ("ls", "idb"):
                if (d / client).exists():
                    shutil.rmtree(d / client)
                    removed.append(f"{d.name}/{client}")
        for name in (
            "webappsstore.sqlite",
            "webappsstore.sqlite-wal",
            "webappsstore.sqlite-shm",
            "storage/ls-archive.sqlite",
        ):
            if (profile_dir / name).exists():
                (profile_dir / name).unlink()
                removed.append(name)
        return removed

    def web_storage_origins(self, profile_dir: Path) -> set[str]:
        out: set[str] = set()
        for d in self._origin_dirs(profile_dir):
            if not any((d / c).is_dir() and any((d / c).iterdir()) for c in ("ls", "idb")):
                continue
            name = d.name.split("^", 1)[0]
            scheme, _, rest = name.partition("+++")
            host, _, port = rest.rpartition("+") if rest.count("+") else (rest, "", "")
            out.add(f"{scheme}://{host or rest}" + (f":{port}" if port.isdigit() else ""))
        return out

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

        cores = (request.device or {}).get("cores") or 8
        if not _is_pos_int(cores):
            raise IdentityInvalid("cores must be a positive integer")

        lang, _, region = (request.locale or "en-US").partition("-")
        langs = [request.locale]
        if lang and lang != request.locale:
            langs.append(lang)

        text_seed = ((seed * 2654435761) & 0x7FFFFFFF) or 1
        camou_config: dict[str, Any] = {
            "navigator.userAgent": _UA_MAP[request.target_os],
            "navigator.platform": _PLATFORM_MAP[request.target_os],
            "navigator.oscpu": _OSCPU_MAP[request.target_os],
            "navigator.hardwareConcurrency": int(cores),
            "navigator.maxTouchPoints": 0,
            "navigator.language": request.locale,
            "navigator.languages": langs,
            "locale:language": lang,
            "locale:all": ", ".join(langs),
            "timezone": request.timezone,
            "screen.width": int(w),
            "screen.height": int(h),
            "aliasmode:canvasSeed": seed,
            "aliasmode:textSeed": text_seed,
            "voices:blockIfNotDefined": True,
        }
        if region:
            camou_config["locale:region"] = region
        if request.geolocation is not None:
            camou_config["geolocation:latitude"] = request.geolocation.latitude
            camou_config["geolocation:longitude"] = request.geolocation.longitude
            camou_config["geolocation:accuracy"] = request.geolocation.accuracy

        payload: dict[str, Any] = {
            "seed": seed,
            "platform": request.target_os,
            "locale": request.locale,
            "timezone": request.timezone,
            "screen": {"width": int(w), "height": int(h)},
            "brand": "Firefox",
            "camou_config": camou_config,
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
            raise IdentityInvalid("aliasmode_firefox seed must be a positive integer")
        if payload.get("platform") != identity.target_os:
            raise IdentityInvalid("payload platform differs from identity target OS")
        if payload.get("locale") != identity.locale:
            raise IdentityInvalid("payload locale differs from identity locale")
        if payload.get("timezone") != identity.timezone:
            raise IdentityInvalid("payload timezone differs from identity timezone")
        screen = payload.get("screen")
        if not isinstance(screen, dict) or not _is_pos_int(screen.get("width")) or not _is_pos_int(screen.get("height")):
            raise IdentityInvalid("screen size is missing or invalid")
        camou = payload.get("camou_config")
        if not isinstance(camou, dict) or not isinstance(camou.get("navigator.userAgent"), str):
            raise IdentityInvalid("camou_config is missing or invalid")
        if camou.get("timezone") != identity.timezone:
            raise IdentityInvalid("camou_config timezone differs from identity timezone")

    def check_compat(self, identity: Identity, worker: WorkerClass) -> CompatResult:
        self.validate_identity(identity)
        if worker.host_os in _DESKTOP_SUPPORTED_ARCHES:
            if worker.arch not in _DESKTOP_SUPPORTED_ARCHES[worker.host_os]:
                raise IncompatibleWorker(
                    f"aliasmode_firefox has no {worker.host_os} {worker.arch} build"
                )
            return CompatResult("ok")
        if worker.host_os == "linux":
            if worker.arch != "amd64":
                raise IncompatibleWorker(f"aliasmode_firefox has no Linux {worker.arch} build")
            return CompatResult("ok")
        raise IncompatibleWorker(f"unsupported worker host OS {worker.host_os!r}")

    def expected_observation(self, identity: Identity) -> dict[str, Any]:
        c = identity.payload["camou_config"]
        expected: dict[str, Any] = {
            "ua": c.get("navigator.userAgent"),
            "platform": c.get("navigator.platform"),
            "oscpu": c.get("navigator.oscpu"),
            "hardwareConcurrency": c.get("navigator.hardwareConcurrency"),
            "timezone": identity.timezone,
            "language": identity.locale,
            "screen.width": c.get("screen.width"),
            "screen.height": c.get("screen.height"),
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

        from ..vendor.foxprofile.chrome_engine.proxy_bridge import ProxyBridge, Upstream

        _ensure_playwright_download_compat()

        self.validate_identity(identity)
        exe = executable_path()
        if exe is None or not exe.is_file():
            raise IdentityInvalid(f"aliasmode_firefox executable not found: {exe}")

        profile_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        self._profile_dir = profile_dir
        self.warnings = []

        headless = display is None
        try:
            if proxy is not None:
                upstream = Upstream.parse(proxy.url())
                self._bridge = await ProxyBridge(upstream).start()
            proxy_opts = {"server": self._bridge.url} if self._bridge else None
            if self._bridge is not None:
                prefs: dict[str, Any] = {
                    "media.peerconnection.ice.proxy_only": True,
                    "media.peerconnection.ice.default_address_only": True,
                    "media.peerconnection.ice.no_host": True,
                }
            else:
                prefs = {"media.peerconnection.ice.default_address_only": True}

            env = {
                k: v
                for k, v in os.environ.items()
                if not k.upper().startswith(("CAMOU_CONFIG", "CAMOU_PREFS"))
            }
            if display and not display.startswith("desktop"):
                env["DISPLAY"] = display
            env.update(chunked_env(identity.payload["camou_config"]))

            self._playwright = await async_playwright().start()
            self._context = await self._playwright.firefox.launch_persistent_context(
                str(profile_dir),
                executable_path=str(exe),
                headless=headless,
                no_viewport=True,
                proxy=proxy_opts,
                firefox_user_prefs=prefs,
                env=env,
                accept_downloads="internal-browser-default",  # type: ignore[arg-type]
                service_workers=service_workers,
                color_scheme="no-override",
                reduced_motion="no-override",
                forced_colors="no-override",
                contrast="no-override",
            )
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


_PW_COMPAT_INSTALLED = False


def _ensure_playwright_download_compat() -> None:
    """Allow skipping Firefox Browser.setDownloadOptions on Playwright 1.65+
    whose `legacyInterceptor` field is rejected by Aliasmode Firefox 159."""
    global _PW_COMPAT_INSTALLED
    if _PW_COMPAT_INSTALLED:
        return
    try:
        from playwright._impl import browser_type as _bt
    except Exception:
        return
    orig = getattr(_bt, "prepare_browser_context_params", None)
    if orig is None or getattr(orig, "_ph_ff_compat", False):
        _PW_COMPAT_INSTALLED = True
        return

    async def _patched(options: dict[str, Any]) -> dict[str, Any]:
        params = await orig(options)
        if options.get("accept_downloads") == "internal-browser-default":
            params["acceptDownloads"] = "internal-browser-default"
        return params

    _patched._ph_ff_compat = True  # type: ignore[attr-defined]
    _bt.prepare_browser_context_params = _patched
    _PW_COMPAT_INSTALLED = True
