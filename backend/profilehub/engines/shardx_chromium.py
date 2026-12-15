"""ShardX Chromium 157 — the second engine (docs/plan/SHARDBROWSER_EVAL.md).

Why it exists: fingerprint-chromium 148 pins a *seed* and derives every value inside
the build, so the WebGL parameter set can never equal a captured device and the
browser reports Chrome 148. ShardX takes a **complete persona document**
(`--fingerprint-profile=<json>`): WebGL parameters and extensions, WebGPU limits,
audio, fonts, client hints and the TLS ClientHello block all came from a real
machine. Chromium 157 is nine versions newer, which is the part sites actually check.

The engine binary is vendored (owner decision 20/11/2026): pinned by sha256 in
BUILD, fetched by ``scripts/fetch_shardx_engine.py``, never downloaded at launch.

The identity payload *is* the persona document — that is what the runner writes to a
temporary file — so the profile's ``fingerprint_hash`` covers the real fingerprint
and two profiles cannot share one by accident.
"""
from __future__ import annotations

import hashlib
import json
import os
import sys
from pathlib import Path
from typing import Any

from .contract import (
    Capability,
    EngineBuild,
    Identity,
    IdentityInvalid,
    IdentityRequest,
    IncompatibleWorker,
    ProxyConfig,
    StopResult,
    WorkerClass,
)

ENGINE_ID = "shardx_chromium"
# Their release ships different Chromium builds per platform (measured 20/11/2026):
# Windows is 158.0.8127.36, macOS arm64 is 157.0.8103.50. A profile is therefore pinned
# to the platform it was created on — see the host-lock guard in coordinator/placement.py.
VERSION_BY_ARCH = {"amd64": "158.0.8127.88", "arm64": "158.0.8127.88"}
BROWSER_VERSION = VERSION_BY_ARCH["amd64"]

BUILD = EngineBuild(
    engine=ENGINE_ID,
    browser_version=BROWSER_VERSION,
    # Filled by scripts/fetch_shardx_engine.py once the archive is vendored; a build
    # without a digest is refused by the worker (never run an unverified engine).
    archive_sha256={"arm64": "ae951c78195b00fe2a475af033833429a1e34e19da57e8baf07a2c73449249d3", "amd64": "8ae1706612836f6d5047f528d75a3508fba51b7a5fe469dc4ef08af4417619c9"},
    adapter_version="1",
    config_schema_version=1,
    snapshot_format="chromium-user-data/v1",
)

# Same Chromium file layout as fingerprint-chromium: caches never belong in a snapshot.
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
    ".ph-persona.json",  # our own persona document, not browser state
)
_LOCK_FILES = ("SingletonLock", "SingletonCookie", "SingletonSocket", "lockfile")

DESKTOP_ARCHES = {"macos": "arm64", "windows": "amd64", "linux": "amd64"}

_SCREEN_DEFAULT = {"windows": (1920, 1080), "macos": (1512, 982), "linux": (1920, 1080)}
_HOST_SUFFIX = {"macos": "Macintosh; Intel Mac OS X 10_15_7", "windows": "Windows NT 10.0; Win64; x64",
                "linux": "X11; Linux x86_64"}


def library_dir() -> Path:
    """Where the vendored persona library lives (220 captured devices, MIT)."""
    env = os.environ.get("SHARDX_FINGERPRINTS")
    if env:
        return Path(env).expanduser()
    # Works in the repo (profilehub/vendor/...) and in the packaged app
    # (<install>/app/vendor/...): search upwards instead of counting directories.
    here = Path(__file__).resolve()
    for base in here.parents[:5]:
        candidate = base / "vendor" / "shardx" / "fingerprints"
        if candidate.is_dir():
            return candidate
    # After an Auto-Update this module lives in <state>/updates/current/profilehub/engines;
    # the persona library stays in the install folder next to the interpreter.
    extra: list[Path] = []
    try:
        exe_parents = Path(sys.executable).resolve().parents
    except (OSError, ValueError):
        exe_parents = []
    if len(exe_parents) > 1:
        extra.append(exe_parents[1] / "app" / "vendor" / "shardx" / "fingerprints")  # Windows <install>\python\pythonw.exe
    if len(exe_parents) > 2:
        extra.append(exe_parents[2] / "vendor" / "shardx" / "fingerprints")  # macOS Resources/python/bin/python3
    extra.append(Path.cwd() / "app" / "vendor" / "shardx" / "fingerprints")
    for candidate in extra:
        if candidate.is_dir():
            return candidate
    return here.parents[2] / "vendor" / "shardx" / "fingerprints"


def executable_path() -> Path:
    """Where the vendored engine lives on this machine.

    Windows: LOCALAPPDATA/ProfileHub/engine/<version>/ShardX-Windows/chrome.exe
    macOS:   /Applications/ShardX.app/Contents/MacOS/ShardX (or a vendored path)
    Both can be overridden with SHARDX_EXECUTABLE, which the agent sets after it
    verifies the pinned archive."""
    env = os.environ.get("SHARDX_EXECUTABLE")
    if env:
        return Path(env).expanduser()
    try:
        from .provision import bundled_executable

        shipped = bundled_executable()
        if shipped is not None:
            return shipped       # the offline installer carries the engine
    except Exception:            # provisioning must never block a launch by itself
        pass
    if sys.platform.startswith("win"):
        base = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
        return base / "ProfileHub" / "engine" / VERSION_BY_ARCH["amd64"] / "ShardX-Windows" / "chrome.exe"
    return Path("/Applications/ShardX.app/Contents/MacOS/ShardX")


def _library() -> dict[str, dict[str, Any]]:
    """Library personas keyed by file stem; loaded once per process."""
    cached = getattr(_library, "_cache", None)
    if cached is None:
        cached = {}
        directory = library_dir()
        if directory.is_dir():
            for path in sorted(directory.glob("*.json")):
                try:
                    doc = json.loads(path.read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    continue
                if isinstance(doc, dict) and doc.get("webgl"):
                    cached[path.stem] = doc
        _library._cache = cached  # type: ignore[attr-defined]
    return cached


def clean_names() -> set[str]:
    """Personas that passed scripts/audit_personas.py (vendor/shardx/clean.json).

    Selection must never land on a persona the audit rejected — the library ships 50
    unfinished Android documents, and a profile pinned to one of those is a tell we
    would have chosen ourselves."""
    cached = getattr(clean_names, "_cache", None)
    if cached is None:
        path = library_dir().parent / "clean.json"
        try:
            cached = set(json.loads(path.read_text(encoding="utf-8")).get("tier_a", []))
        except (OSError, ValueError):
            cached = set()
        clean_names._cache = cached  # type: ignore[attr-defined]
    return cached


def personas_for(target_os: str) -> list[str]:
    """Clean personas of one family, in a stable order (for picking an unused one)."""
    prefix = {"macos": "mac", "windows": "win", "linux": "linux"}.get(target_os, "")
    clean = clean_names()
    return sorted(k for k in _library() if k.startswith(prefix) and (not clean or k in clean))


def _pick_persona(target_os: str, device: dict[str, Any] | None, seed: int | None,
                  pinned: str | None = None) -> tuple[str, dict[str, Any]]:
    """A clean library profile for this OS, chosen deterministically from the seed (3).

    Hash the seed instead of indexing by modulo: two profiles drawn close together no
    longer land on adjacent GPUs, and the same seed always picks the same machine."""
    prefix = {"macos": "mac", "windows": "win", "linux": "linux"}.get(target_os)
    if prefix is None:
        raise IdentityInvalid(f"shardx has no persona family for {target_os}")
    clean = clean_names()
    if pinned:
        # Pinned at create time and read back by coordinator/initial.py: never substitute
        # another machine silently (review 20/11, item 4).
        if pinned not in _library():
            raise IdentityInvalid(f"persona {pinned!r} không có trong thư viện {library_dir()}")
        if clean and pinned not in clean:
            raise IdentityInvalid(f"persona {pinned!r} đã bị loại khi chấm (docs/plan/SHARDX_PERSONA_AUDIT.md)")
        return pinned, json.loads(json.dumps(_library()[pinned]))
    candidates = sorted(k for k in _library()
                        if k.startswith(prefix) and (not clean or k in clean))
    if not candidates:
        raise IdentityInvalid(
            f"persona library missing ({library_dir()}); run scripts/fetch_shardx_engine.py --library")
    # Prefer a persona whose GPU family matches the requested device, when it names one.
    gpu_text = json.dumps(device or {}).lower()
    narrowed = [k for k in candidates if any(tok in gpu_text for tok in k.split("-")[1:3] if len(tok) > 2)]
    pool = narrowed or candidates
    digest = hashlib.blake2b(str(seed or 0).encode(), digest_size=8).digest()
    name = pool[int.from_bytes(digest, "big") % len(pool)]
    return name, json.loads(json.dumps(_library()[name]))  # deep copy


def _normalise(persona: dict[str, Any]) -> dict[str, Any]:
    """Repair the mechanical faults in the shipped library (docs/plan/SHARDX_PERSONA_AUDIT.md).

    The 50 Android personas carry ``platform: "Linux armv81"`` (a typo), ``timezone: "auto"``
    and an empty language list; without this they fail validation and cannot be pinned."""
    nav = persona.setdefault("navigator", {})
    if nav.get("platform_value") == "Linux armv81":
        nav["platform_value"] = "Linux armv8l"
    if persona.get("timezone") in (None, "", "auto"):
        persona["timezone"] = None  # the identity request supplies the real zone
    screen = persona.get("screen") or {}
    if screen.get("width") and screen.get("height") and screen["width"] > screen["height"] * 1.2:
        screen["width"], screen["height"] = screen["height"], screen["width"]
        if screen.get("avail_width") and screen.get("avail_height"):
            screen["avail_width"], screen["avail_height"] = screen["avail_height"], screen["avail_width"]
    return persona


def _apply_request(persona: dict[str, Any], request: IdentityRequest) -> dict[str, Any]:
    """Overlay what the profile must present (locale, timezone, screen, cores, geo)."""
    nav = persona.setdefault("navigator", {})
    base = request.locale.split("-")[0]
    nav["language"] = request.locale
    langs = [request.locale]
    if base and base != request.locale:
        langs.append(base)
    if base != "en":
        langs += ["en-US", "en"]
    elif request.locale != "en-US":
        langs.append("en-US")
    nav["languages"] = langs
    q_parts = [langs[0]] + [f"{lang};q={max(0.5, round(1.0 - 0.1 * idx, 1))}" for idx, lang in enumerate(langs[1:], 1)]
    nav["accept_language"] = ",".join(q_parts)
    version = VERSION_BY_ARCH.get((request.device or {}).get("arch", "amd64"), BROWSER_VERSION)
    nav["user_agent"] = (f"Mozilla/5.0 ({_HOST_SUFFIX[request.target_os]}) AppleWebKit/537.36 "
                         f"(KHTML, like Gecko) Chrome/{version.split('.')[0]}.0.0.0 Safari/537.36")
    hints = persona.get("client_hints") or {}
    if hints:
        hints["brand_version"] = version.split(".")[0]
        hints["brand_full_version"] = version
    persona["timezone"] = request.timezone
    persona["icu_locale"] = request.locale
    device = request.device or {}
    width, height = (_SCREEN_DEFAULT[request.target_os] if not device.get("screen")
                     else (device["screen"]["width"], device["screen"]["height"]))
    screen = persona.setdefault("screen", {})
    screen.update({"width": width, "height": height, "avail_width": width,
                   "avail_height": height - (26 if request.target_os == "macos" else 40)})
    window = persona.setdefault("window", {})
    window.update({"outer_width": width, "outer_height": height,
                   "inner_width": width, "inner_height": max(600, height - 120)})
    if device.get("cores"):
        nav["hardware_concurrency"] = int(device["cores"])
    if device.get("os_version"):
        # The create form pinned an OS version; the persona must present exactly that, or the
        # coordinator refuses the identity (device.os_version mismatch).
        nav["platform_version"] = device["os_version"]
        hints = persona.setdefault("client_hints", {})
        if hints:
            hints["platform_version"] = device["os_version"]
    if request.geolocation is not None:
        persona["geolocation"] = {"latitude": request.geolocation.latitude,
                                  "longitude": request.geolocation.longitude,
                                  "accuracy": request.geolocation.accuracy}
    persona["_meta"] = {"source": "profilehub", "library": persona.get("name", ""),
                        "seed": request.seed, "build": BUILD.id,
                        # which screen/CPU combination this profile claims on top of the capture
                        "variant": f"{screen.get('width')}x{screen.get('height')}@{nav.get('hardware_concurrency')}"}
    return persona


class ShardxChromiumProvider:
    engine_id = ENGINE_ID
    build = BUILD

    def __init__(self) -> None:
        self._engine: Any = None
        self._profile_dir: Path | None = None
        self.warnings: list[str] = []

    def capabilities(self) -> frozenset[Capability]:
        # No TARGET_OS_FONTS: fonts come from the captured persona, not from the host OS files.
        return frozenset(
            {
                Capability.FULL_CONFIG_PIN,
                Capability.PROXY_HTTP_AUTH,
                Capability.PROXY_SOCKS5_AUTH,
                Capability.GEOLOCATION_PIN,
                Capability.WEBRTC_BLOCK,
                Capability.OVERLAY_EXPORT,
                Capability.ARCH_ARM64,
                Capability.ARCH_AMD64,
            }
        )

    def session_exclusions(self) -> tuple[str, ...]:
        return _EXCLUSIONS

    def lock_files(self, profile_dir: Path) -> list[str]:
        return [name for name in _LOCK_FILES if os.path.lexists(profile_dir / name)]

    # --- identity ---------------------------------------------------------

    def generate_identity(self, request: IdentityRequest) -> Identity:
        name, persona = _pick_persona(request.target_os, request.device, request.seed, request.persona)
        persona = _apply_request(_normalise(persona), request)
        persona.setdefault("_meta", {})["library"] = name
        return Identity(
            engine=ENGINE_ID,
            engine_build_id=BUILD.id,
            config_schema_version=BUILD.config_schema_version,
            target_os=request.target_os,
            locale=request.locale,
            timezone=request.timezone,
            geolocation=request.geolocation,
            payload=persona,
        )

    def validate_identity(self, identity: Identity) -> None:
        if identity.engine != ENGINE_ID:
            raise IdentityInvalid(f"identity is for {identity.engine}, not {ENGINE_ID}")
        if identity.engine_build_id != BUILD.id:
            raise IdentityInvalid(f"identity is pinned to {identity.engine_build_id}, this runtime is {BUILD.id}")
        payload = identity.payload or {}
        for key in ("navigator", "screen", "webgl", "tls"):
            if not isinstance(payload.get(key), dict):
                raise IdentityInvalid(f"persona is missing its {key} block")
        if payload["navigator"].get("platform_value") and identity.target_os == "windows":
            if payload["navigator"]["platform_value"] != "Win32":
                raise IdentityInvalid("persona platform does not match the identity target OS")
        if identity.locale != payload.get("icu_locale") and identity.locale != payload["navigator"].get("language"):
            raise IdentityInvalid("persona language differs from the identity locale")

    def expected_observation(self, identity: Identity) -> dict[str, Any]:
        payload = identity.payload
        return {
            "platform": payload["navigator"].get("platform_value"),
            "hardwareConcurrency": payload["navigator"].get("hardware_concurrency"),
            "timezone": identity.timezone,
            "language": identity.locale,
            "screen.width": payload["screen"]["width"],
            "screen.height": payload["screen"]["height"],
        }

    def display_geometry(self, identity: Identity) -> tuple[int, int]:
        screen = identity.payload["screen"]
        return screen["width"], screen["height"]

    def check_compat(self, identity: Identity, worker: WorkerClass) -> Any:
        from .contract import CompatResult

        if worker.host_os in DESKTOP_ARCHES:
            # Unlike fingerprint-chromium, a cross-OS persona is allowed: the engine paints
            # fonts, screen metrics and client hints, so a Windows persona on a Mac is honest.
            if worker.arch != DESKTOP_ARCHES[worker.host_os]:
                raise IncompatibleWorker(f"shardx has no build for {worker.host_os} {worker.arch}")
            return CompatResult("ok")
        if worker.host_os != "linux":
            raise IncompatibleWorker("runtime workers are Linux only")
        return CompatResult("ok")

    # --- lifecycle --------------------------------------------------------

    def engine_for(self, identity: Identity, profile_dir: Path, proxy: Any, display: str | None,
                   service_workers: str = "allow") -> Any:
        from ..vendor.foxprofile.chrome_engine.engine import (
            WEBRTC_POLICY_DIRECT,
            WEBRTC_POLICY_PROXY,
            ChromeEngine,
            set_webrtc_policy,
        )

        self.validate_identity(identity)
        executable = executable_path()
        if not executable.is_file():
            from .provision import EngineProvisionError, ensure_engine

            try:
                executable = ensure_engine()
            except EngineProvisionError as exc:
                raise IdentityInvalid(f"shardx engine not available: {exc}") from exc
        set_webrtc_policy(profile_dir, WEBRTC_POLICY_PROXY if proxy else WEBRTC_POLICY_DIRECT)
        # Inside the profile dir so it is cleaned up with it; excluded from snapshots.
        persona_file = Path(profile_dir) / ".ph-persona.json"
        persona_file.parent.mkdir(parents=True, exist_ok=True)
        persona_file.write_text(json.dumps(identity.payload, ensure_ascii=False), encoding="utf-8")
        headless: bool | str = display is None or ("offscreen" if display == "desktop-offscreen" else False)
        return ChromeEngine(
            profile_dir,
            executable=executable,
            proxy=proxy.url() if proxy else None,
            headless=headless,
            geoip=False,
            geolocation=identity.geolocation.as_dict() if identity.geolocation else None,
            service_workers=service_workers,
            extra_args=(f"--fingerprint-profile={persona_file}", "--shardx-automation",
                        "--no-first-run", "--no-default-browser-check"),
        )

    def reset_web_storage(self, profile_dir: Path) -> list[str]:
        from .fingerprint_chromium import FingerprintChromiumProvider

        return FingerprintChromiumProvider().reset_web_storage(profile_dir)

    def web_storage_origins(self, profile_dir: Path) -> set[str]:
        from .fingerprint_chromium import FingerprintChromiumProvider

        return FingerprintChromiumProvider().web_storage_origins(profile_dir)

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
        return StopResult(clean=closed, browser_exited=closed, lock_files=locks, detail=detail)

    def diagnostics(self) -> dict[str, Any]:
        return {"engine": self.engine_id, "build": self.build.id, "warnings": self.warnings}
