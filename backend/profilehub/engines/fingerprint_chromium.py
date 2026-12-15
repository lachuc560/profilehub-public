"""fingerprint-chromium provider, built on FoxProfile's `chrome_engine`.

fingerprint-chromium (adryfish, BSD-3) is a third-party patched Chromium that
derives most of the device from one seed. FoxProfile's engine adds the
persona (OS, OS version, brand, cores, timezone, locale), the proxy bridge for
proxies with credentials and the removal of observable Playwright switches.

ProfileHub uses that engine as is, with the persona taken from the stored
identity (never generated or regenerated at launch), no GeoIP lookup at launch,
the position pinned, and the window/screen size pinned through the X display:
headed Chromium reports the real screen, which on a worker is the Xvfb size.
"""

from __future__ import annotations

import os
from dataclasses import asdict
from pathlib import Path
from typing import Any

from .contract import (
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

BUILD = EngineBuild(
    engine="fingerprint_chromium",
    browser_version="148.0.7778.215",
    archive_sha256={"amd64": "70d239830332e5820aa34dfcb284161cac0429eee25da642830afe04bda717f4"},
    adapter_version="1",
    config_schema_version=1,
    snapshot_format="chromium-user-data/v1",
)

# Screen sizes offered per target OS (the display is the device's screen).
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


# Desktop mode (ADR-006): the host OS a desktop machine runs, and the only
# architecture fingerprint-chromium ships for it (the macOS build is arm64).
DESKTOP_ARCHES = {"macos": "arm64", "windows": "amd64"}


def executable_path() -> str | None:
    return os.environ.get("FPCHROMIUM_EXECUTABLE_PATH") or None


# Font names only a Linux desktop has. With a Windows or macOS persona the
# browser's own per-seed font noise reports one of them for about 1 seed in 6
# (measured 2026-10-11: "Noto Sans", "Loma", "WenQuanYi Zen Hei"; hiding the
# fonts from fontconfig does not change it). The result depends only on the
# seed, headless or headed, so such a seed is drawn again when the identity is
# generated (in the runtime image, offline).
LINUX_FONT_NAMES = (
    "DejaVu Sans", "DejaVu Serif", "DejaVu Sans Mono", "Liberation Sans", "Liberation Serif", "Liberation Mono",
    "Noto Sans", "Noto Serif", "Noto Mono", "Noto Sans Mono", "Ubuntu", "Ubuntu Mono", "Cantarell", "FreeSans",
    "FreeSerif", "FreeMono", "Loma", "Garuda", "Kinnari", "Norasi", "Purisa", "Sawasdee", "Umpush", "Waree",
    "Tlwg Typo", "WenQuanYi Zen Hei", "WenQuanYi Micro Hei", "IPAGothic", "IPAPGothic", "Unifont",
    "Bitstream Charter", "Courier 10 Pitch", "Droid Sans", "Nimbus Sans", "Nimbus Roman", "URW Gothic",
)
# Width probe, the way fingerprint scripts test for a font: a name counts as
# present when it changes the width of a generic family.
_FONT_PROBE_JS = """(names) => {
  const c = document.createElement('canvas').getContext('2d');
  const text = 'mmmmmmmmmmlli1WWQ@#';
  const bases = ['monospace', 'serif', 'sans-serif'];
  const width = (font) => { c.font = '72px ' + font; return c.measureText(text).width; };
  const base = bases.map(width);
  return names.filter((n) => bases.some((b, i) => width('"' + n + '", ' + b) !== base[i]));
}"""
MAX_SEED_DRAWS = 12


def font_check_enabled(target_os: str) -> bool:
    """Only where the browser runs (the runtime image) and for a desktop persona
    that is not Linux; PH_IDENTITY_FONT_CHECK=0 turns it off."""
    return (target_os != "linux" and executable_path() is not None
            and os.environ.get("PH_IDENTITY_FONT_CHECK", "1") != "0")


class FingerprintChromiumProvider:
    engine_id = "fingerprint_chromium"
    build = BUILD

    def __init__(self) -> None:
        self._engine: Any = None
        self._profile_dir: Path | None = None
        self.warnings: list[str] = []

    def capabilities(self) -> frozenset[Capability]:
        # No TARGET_OS_FONTS: fonts come from the host (FoxProfile README).
        # No ARCH_ARM64: upstream ships no Linux arm64 build.
        return frozenset(
            {
                Capability.PROXY_HTTP_AUTH,
                Capability.PROXY_SOCKS5_AUTH,
                Capability.GEOLOCATION_PIN,
                Capability.OVERLAY_EXPORT,
                Capability.ARCH_AMD64,
            }
        )

    def session_exclusions(self) -> tuple[str, ...]:
        return _EXCLUSIONS

    def lock_files(self, profile_dir: Path) -> list[str]:
        return [name for name in _LOCK_FILES if os.path.lexists(profile_dir / name)]

    # Chromium keeps localStorage and IndexedDB of every origin in these directories.
    _WEB_STORAGE = ("Default/Local Storage", "Default/IndexedDB", "Default/WebStorage")

    def reset_web_storage(self, profile_dir: Path) -> list[str]:
        """Before an overlay is applied: drop every origin's localStorage and
        IndexedDB, so the checkpoint is their only source (deleted origins and
        databases stay deleted).

        Loss contract (ADR-003, REVIEW_V6 §4): Default/WebStorage also holds
        the Cache API, which is dropped with it and NOT restored by the overlay
        (offline data of sites that use the Cache API can be lost). Cookies come
        from the overlay; service workers, permissions and the HTTP/disk cache
        (not packed in a full) are whatever the full base kept."""
        import shutil

        removed = []
        for rel in self._WEB_STORAGE:
            if (profile_dir / rel).exists():
                shutil.rmtree(profile_dir / rel)
                removed.append(rel)
        return removed

    def web_storage_origins(self, profile_dir: Path) -> set[str]:
        """Origins with IndexedDB on disk (directory names; localStorage lives in
        one LevelDB and cannot be listed without parsing it)."""
        out = set()
        idb = profile_dir / "Default" / "IndexedDB"
        for d in idb.iterdir() if idb.is_dir() else []:
            name = d.name.split(".indexeddb", 1)[0]
            scheme, _, rest = name.partition("_")
            host, _, port = rest.rpartition("_")
            if scheme in ("http", "https") and host:
                out.add(f"{scheme}://{host}" + ("" if port in ("0", "") else f":{port}"))
        return out

    # --- identity ---------------------------------------------------------

    def generate_identity(self, request: IdentityRequest) -> Identity:
        """A new persona; in the runtime image, one whose font noise shows no
        Linux font name (LINUX_FONT_NAMES), drawn again until it does not."""
        check = font_check_enabled(request.target_os)
        for draw in range(MAX_SEED_DRAWS if check else 1):
            identity = self._draw(request, request.seed if draw == 0 else None)
            if not check:
                return identity
            shown = self._linux_fonts_shown(identity)
            if not shown:
                identity.payload["font_check"] = {"linux_font_names": [], "seed_draws": draw + 1}
                self.validate_identity(identity)
                return identity
        raise IdentityInvalid(f"every one of {MAX_SEED_DRAWS} seeds shows a Linux font name ({', '.join(shown)})")

    def _linux_fonts_shown(self, identity: Identity) -> list[str]:
        """Start the browser once, offline and headless, with this identity and
        list the Linux-only font names a page would find."""
        import asyncio
        import shutil
        import tempfile

        async def probe() -> list[str]:
            profile_dir = Path(tempfile.mkdtemp(prefix="ph-fontcheck-"))
            engine = self.engine_for(identity, profile_dir, None, None)
            try:
                context = await engine.start()
                page = context.pages[0] if context.pages else await context.new_page()
                return list(await page.evaluate(_FONT_PROBE_JS, list(LINUX_FONT_NAMES)))
            finally:
                await engine.stop()
                shutil.rmtree(profile_dir, ignore_errors=True)

        return asyncio.run(probe())

    def _draw(self, request: IdentityRequest, seed: int | None) -> Identity:
        from dataclasses import replace
        from random import Random

        from ..vendor.foxprofile.chrome_engine import persona as personas
        from . import devices

        persona = personas.generate(
            request.target_os,
            seed=seed,
            brand=request.brand or "Chrome",
            timezone=request.timezone,
            locale=request.locale,
        )
        device = request.device
        if device:
            # The device preset (engines/devices.py). The GPU is the seed's: the
            # browser has no switch for it.
            persona = replace(persona, hardware_concurrency=device["cores"],
                              platform_version=device.get("os_version") or persona.platform_version)
            width, height = device["screen"]["width"], device["screen"]["height"]
        else:
            width, height = Random(f"screen:{persona.seed}").choice(SCREENS[request.target_os])
        identity = Identity(
            engine=self.engine_id,
            engine_build_id=self.build.id,
            config_schema_version=self.build.config_schema_version,
            target_os=request.target_os,
            locale=request.locale,
            timezone=request.timezone,
            geolocation=request.geolocation,
            payload={"persona": asdict(persona), "screen": {"width": width, "height": height}},
        )
        self.validate_identity(identity)
        wrong = devices.mismatch(device, identity)
        if wrong:
            raise IdentityInvalid(f"the generated identity does not present the requested {wrong}")
        return identity

    def _persona(self, identity: Identity) -> Any:
        from ..vendor.foxprofile.chrome_engine.persona import Persona, PersonaError

        data = identity.payload.get("persona")
        if not isinstance(data, dict):
            raise IdentityInvalid("persona is missing")
        try:
            persona = Persona.from_json(data)
        except (PersonaError, TypeError, ValueError) as e:
            raise IdentityInvalid(f"persona is invalid: {e}") from e
        unknown = set(data) - set(asdict(persona))
        if unknown:
            raise IdentityInvalid(f"unknown persona fields: {', '.join(sorted(unknown))}")
        return persona

    def validate_identity(self, identity: Identity) -> None:
        if identity.engine != self.engine_id:
            raise IdentityInvalid(f"identity is for {identity.engine}, not {self.engine_id}")
        if identity.engine_build_id != self.build.id:
            # No silent migration: an identity pinned to another build needs an explicit one (V4-04).
            raise IdentityInvalid(f"identity is pinned to {identity.engine_build_id}, this runtime is {self.build.id}")
        if identity.config_schema_version != self.build.config_schema_version:
            raise IdentityInvalid(
                f"config schema v{identity.config_schema_version} needs a migration "
                f"to v{self.build.config_schema_version}"
            )
        persona = self._persona(identity)
        if persona.platform != identity.target_os:
            raise IdentityInvalid("persona platform differs from the identity target OS")
        if persona.timezone != identity.timezone or persona.locale != identity.locale:
            raise IdentityInvalid("persona timezone/locale differ from the identity")
        screen = identity.payload.get("screen")
        if (
            not isinstance(screen, dict)
            or not isinstance(screen.get("width"), int)
            or not isinstance(screen.get("height"), int)
        ):
            raise IdentityInvalid("screen size is missing")

    def check_compat(self, identity: Identity, worker: WorkerClass) -> CompatResult:
        from ..vendor.foxprofile.chrome_engine import persona as personas

        persona = self._persona(identity)
        if worker.host_os in DESKTOP_ARCHES:
            # Desktop mode (ADR-006): fonts, screen and scrollbars are the
            # machine's, so the persona's OS must be the machine's OS.
            if persona.platform != worker.host_os:
                raise IncompatibleWorker(
                    f"a {persona.platform} profile cannot run on a {worker.host_os} machine: the machine's fonts, "
                    "screen and scrollbars would show through")
            if worker.arch != DESKTOP_ARCHES[worker.host_os]:
                raise IncompatibleWorker(f"fingerprint-chromium has no {worker.host_os} {worker.arch} build")
            return CompatResult("ok")
        if worker.host_os != "linux":
            raise IncompatibleWorker("runtime workers are Linux only")
        if worker.arch not in self.build.archive_sha256:
            raise IncompatibleWorker(f"fingerprint-chromium has no Linux {worker.arch} build")
        level, reason = personas.compatibility(worker.host_os, persona.platform)
        if level == personas.UNSUPPORTED:
            raise IncompatibleWorker(reason)
        return CompatResult(level, (reason,) if reason else ())

    def expected_observation(self, identity: Identity) -> dict[str, Any]:
        persona = self._persona(identity)
        platform = {"windows": "Win32", "macos": "MacIntel", "linux": "Linux x86_64"}[persona.platform]
        expected: dict[str, Any] = {
            "platform": platform,
            "hardwareConcurrency": persona.hardware_concurrency,
            "timezone": identity.timezone,
            "language": identity.locale,
            "screen.width": identity.payload["screen"]["width"],
            "screen.height": identity.payload["screen"]["height"],
        }
        if identity.geolocation:
            expected["geolocation"] = identity.geolocation.as_dict()
        return expected

    def display_geometry(self, identity: Identity) -> tuple[int, int]:
        screen = identity.payload["screen"]
        return screen["width"], screen["height"]

    # --- lifecycle --------------------------------------------------------

    def engine_for(
        self,
        identity: Identity,
        profile_dir: Path,
        proxy: ProxyConfig | None,
        display: str | None,
        service_workers: str = "allow",
    ) -> Any:
        from ..vendor.foxprofile.chrome_engine.engine import (
            WEBRTC_POLICY_DIRECT,
            WEBRTC_POLICY_PROXY,
            ChromeEngine,
            set_webrtc_policy,
        )

        self.validate_identity(identity)
        exe = executable_path()
        # fingerprint-chromium ignores Chrome's WebRTC switch, so the only place the
        # policy sticks is the profile's preferences. Without this, a proxied profile
        # still sends UDP straight out and a page reads the machine's real address
        # (measured 04/11/2026: CreepJS and browserleaks both showed it).
        set_webrtc_policy(profile_dir, WEBRTC_POLICY_PROXY if proxy else WEBRTC_POLICY_DIRECT)
        # None: headless (identity checks); "desktop": a real window on the
        # person's screen; "desktop-offscreen": DEV tests on a desktop; else an X display.
        headless: bool | str = display is None or ("offscreen" if display == "desktop-offscreen" else False)
        return ChromeEngine(
            profile_dir,
            persona=self._persona(identity),
            proxy=proxy.url() if proxy else None,
            headless=headless,
            geoip=False,
            executable=exe,
            geolocation=identity.geolocation.as_dict() if identity.geolocation else None,
            service_workers=service_workers,
        )

    async def start(
        self,
        identity: Identity,
        profile_dir: Path,
        proxy: ProxyConfig | None,
        display: str | None,
        service_workers: str = "allow",
    ) -> Any:
        profile_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        if display and not display.startswith("desktop"):
            os.environ["DISPLAY"] = display
        self._profile_dir = profile_dir
        self._engine = self.engine_for(identity, profile_dir, proxy, display, service_workers)
        context = await self._engine.start()
        self.warnings = list(self._engine.warnings)
        return context

    async def stop(self) -> StopResult:
        closed = False
        detail = ""
        if self._engine is not None:
            context = self._engine.context
            try:
                if context is not None:
                    await context.close()
                    closed = True
            except Exception as e:
                detail = f"{type(e).__name__}: {e}"[:300]
            await self._engine.stop()
            self._engine = None
        locks = self.lock_files(self._profile_dir) if self._profile_dir else []
        # Lock files alone do not decide: Firefox's fast shutdown leaves its
        # "lock" symlink behind even after exit code 0. The runner confirms no
        # browser process is left before it calls the close clean.
        return StopResult(clean=closed, browser_exited=closed, lock_files=locks, detail=detail)

    def diagnostics(self) -> dict[str, Any]:
        return {"engine": self.engine_id, "build": self.build.id, "warnings": self.warnings}
