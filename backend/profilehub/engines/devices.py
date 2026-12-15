"""Device presets: the machine a profile presents (identity request, ADR-004).

When a profile is created it gets a device: a kind (laptop, office PC,
high-end PC) and concrete values drawn from what real machines of that kind
report. The worker generates the identity under these values in the engine
image, the coordinator checks that every one was honoured, and the identity
pins them for the profile's whole life.

Only values the engine really pins are offered:

- screen: Camoufox config; fingerprint-chromium through the X display size;
- logical CPU cores (navigator.hardwareConcurrency). The runtime container is
  pinned to that many CPUs, so timing a page's workers measures the same count
  (agent/runtime_backend.py), and placement only uses workers with enough CPUs;
- GPU, Camoufox only: Firefox's own sanitised WebGL renderer buckets (a real
  Firefox on an RTX 4060 reports "NVIDIA GeForce GTX 980, or similar"), each
  with recorded WebGL parameters. fingerprint-chromium derives its GPU from the
  seed and has no switch for it;
- OS version, fingerprint-chromium only (client hints platformVersion).
  Firefox reports no OS version beyond the user agent.

RAM is not offered: Firefox does not expose navigator.deviceMemory, Chrome
reports the running machine's memory capped at 8 GB. Canvas, audio, font and
voice noise are drawn per profile by the engine.

Pure data and checks: imported by the coordinator, the API and the engine
providers inside the runtime images.
"""

from __future__ import annotations

import secrets
from dataclasses import dataclass
from random import Random
from typing import Any

KINDS = ("laptop", "office", "highend")
KIND_WEIGHTS = {"laptop": 0.5, "office": 0.3, "highend": 0.2}


class DeviceError(ValueError):
    """A device that is not in the catalog, or not what the identity presents."""

    def __init__(self, field: str, message: str) -> None:
        super().__init__(message)
        self.field = field


@dataclass(frozen=True)
class Gpu:
    vendor: str
    renderer: str
    label: str


# (vendor, renderer) exactly as Firefox reports them; tests check each pair is
# one Camoufox has recorded WebGL parameters for (camoufox.webgl.firefox_gpus).
GPUS: dict[str, dict[str, Gpu]] = {
    "windows": {
        "intel": Gpu("Google Inc. (Intel)", "ANGLE (Intel, Intel(R) HD Graphics Direct3D11 vs_5_0 ps_5_0), or similar",
                     "Intel UHD / Iris (tích hợp)"),
        "intel_entry": Gpu("Google Inc. (Intel)",
                           "ANGLE (Intel, Intel(R) HD Graphics 400 Direct3D11 vs_5_0 ps_5_0), or similar",
                           "Intel HD (máy phổ thông)"),
        "nvidia": Gpu("Google Inc. (NVIDIA)",
                      "ANGLE (NVIDIA, NVIDIA GeForce GTX 980 Direct3D11 vs_5_0 ps_5_0), or similar",
                      "NVIDIA GeForce GTX / RTX"),
        "amd": Gpu("Google Inc. (AMD)", "ANGLE (AMD, Radeon R9 200 Series Direct3D11 vs_5_0 ps_5_0), or similar",
                   "AMD Radeon (card rời)"),
        "intel_arc": Gpu("Google Inc. (Intel)",
                         "ANGLE (Intel, Intel(R) Arc(TM) A750 Graphics Direct3D11 vs_5_0 ps_5_0), or similar",
                         "Intel Arc (card rời)"),
    },
    "macos": {
        "apple": Gpu("Apple", "Apple M1, or similar", "Apple Silicon M1–M4"),
    },
    "linux": {
        "intel": Gpu("Intel", "Intel(R) HD Graphics, or similar", "Intel UHD / Iris (tích hợp)"),
        "intel_entry": Gpu("Intel", "Intel(R) HD Graphics 400, or similar", "Intel HD (máy phổ thông)"),
        "nvidia": Gpu("NVIDIA Corporation", "NVIDIA GeForce GTX 980, or similar", "NVIDIA GeForce GTX / RTX"),
        "amd": Gpu("AMD", "Radeon R9 200 Series, or similar", "AMD Radeon (card rời)"),
    },
}


@dataclass(frozen=True)
class Kind:
    label: str
    hint: str
    screens: tuple[tuple[int, int, float], ...]  # width, height, weight
    cores: tuple[tuple[int, float], ...]
    gpus: tuple[tuple[str, float], ...]


# Screens are CSS pixels as the browser reports them (a 1920x1080 laptop panel
# at 125% scaling reports 1536x864). Every one is a size the Firefox
# fingerprint model can generate exactly for that OS, and none is under the
# 1366x768 floor Camoufox lifts older geometry to. Core counts are ones real
# desktops ship (Apple Silicon: 8 and up).
CATALOG: dict[str, dict[str, Kind]] = {
    "windows": {
        "laptop": Kind("Laptop phổ thông", "Laptop văn phòng/học tập, màn 14–15,6 inch",
                       ((1536, 864, 0.4), (1920, 1080, 0.35), (1366, 768, 0.25)),
                       ((8, 0.45), (4, 0.25), (12, 0.2), (16, 0.1)),
                       (("intel", 0.85), ("intel_entry", 0.15))),
        "office": Kind("PC văn phòng", "Máy bàn văn phòng, màn rời 21–27 inch",
                       ((1920, 1080, 0.65), (1600, 900, 0.15), (2560, 1440, 0.2)),
                       ((8, 0.35), (6, 0.25), (4, 0.2), (12, 0.2)),
                       (("intel", 1.0),)),
        "highend": Kind("PC cấu hình cao", "Máy chơi game/đồ họa, card rời",
                        ((1920, 1080, 0.45), (2560, 1440, 0.4), (3840, 2160, 0.15)),
                        ((16, 0.35), (12, 0.3), (20, 0.15), (24, 0.2)),
                        (("nvidia", 0.75), ("amd", 0.2), ("intel_arc", 0.05))),
    },
    "macos": {
        "laptop": Kind("MacBook Air / Pro", "MacBook chip Apple M-series",
                       ((1470, 956, 0.3), (1512, 982, 0.3), (1440, 900, 0.25), (1728, 1117, 0.15)),
                       ((8, 0.5), (10, 0.25), (12, 0.15), (14, 0.1)),
                       (("apple", 1.0),)),
        "office": Kind("iMac / Mac mini", "Máy bàn Apple, màn rời hoặc iMac",
                       ((1920, 1080, 0.5), (2560, 1440, 0.5)),
                       ((8, 0.5), (10, 0.35), (12, 0.15)),
                       (("apple", 1.0),)),
        "highend": Kind("Mac Studio / MacBook Pro Max", "Chip Pro/Max, nhiều nhân",
                        ((2560, 1440, 0.6), (1920, 1080, 0.4)),
                        ((12, 0.35), (14, 0.25), (16, 0.25), (20, 0.15)),
                        (("apple", 1.0),)),
    },
    "linux": {
        "laptop": Kind("Laptop phổ thông", "Laptop chạy Ubuntu/Mint",
                       ((1920, 1080, 0.6), (1366, 768, 0.4)),
                       ((8, 0.6), (4, 0.4)),
                       (("intel", 0.7), ("intel_entry", 0.3))),
        "office": Kind("PC văn phòng", "Máy bàn chạy Linux",
                       ((1920, 1080, 0.6), (1920, 1200, 0.2), (2560, 1440, 0.2)),
                       ((8, 0.5), (4, 0.25), (12, 0.25)),
                       (("intel", 1.0),)),
        "highend": Kind("PC cấu hình cao", "Máy trạm/chơi game, card rời",
                        ((1920, 1080, 0.5), (2560, 1440, 0.5)),
                        ((16, 0.4), (12, 0.35), (24, 0.25)),
                        (("nvidia", 0.6), ("amd", 0.4))),
    },
}

# fingerprint-chromium only: navigator.userAgentData platformVersion. Windows
# 10.0.0 = Windows 10, 15.0.0 = Windows 11 23H2, 19.0.0 = Windows 11 24H2 and later.
OS_VERSIONS: dict[str, tuple[tuple[str, str, float], ...]] = {
    "windows": (("19.0.0", "Windows 11 (24H2)", 0.5), ("15.0.0", "Windows 11 (23H2)", 0.2),
                ("10.0.0", "Windows 10", 0.3)),
    "macos": (("15.6.1", "macOS 15 Sequoia", 0.45), ("26.0.1", "macOS 26 Tahoe", 0.3),
              ("14.7.6", "macOS 14 Sonoma", 0.25)),
    "linux": (("6.8.0", "Linux 6.8", 0.5), ("6.11.0", "Linux 6.11", 0.3), ("6.14.0", "Linux 6.14", 0.2)),
}

ENGINE_PINS = {
    "fingerprint_chromium": {"screen", "cores", "os_version"},
    # ShardX paints a captured persona; the catalog only fills values the caller left
    # out when a persona had no opinion (screen/cores come from the capture itself).
    "shardx_chromium": {"screen", "cores", "os_version"},
    "aliasmode_chromium": {"screen"},
    "aliasmode_firefox": {"screen"},
    "chromaphore_chromium": {"screen"},
}


def _pick(rng: Random, weighted: tuple[tuple[Any, ...], ...]) -> tuple[Any, ...]:
    return rng.choices(weighted, weights=[w[-1] for w in weighted], k=1)[0]


def _kind(target_os: str, kind: str) -> Kind:
    try:
        return CATALOG[target_os][kind]
    except KeyError:
        raise DeviceError("kind", f"không có loại máy {kind!r} cho {target_os}") from None


def draw(engine: str, target_os: str, kind: str | None = None, *, max_cores: int | None = None,
         rng: Random | None = None) -> dict[str, Any]:
    """A random device of `kind` (any kind, weighted, when None)."""
    if engine not in ENGINE_PINS:
        raise DeviceError("engine", f"engine {engine!r} không hợp lệ")
    rng = rng or Random(secrets.randbits(64))
    if kind is None:
        kind = _pick(rng, tuple((k, KIND_WEIGHTS[k]) for k in KINDS if _fits(target_os, k, max_cores)) or
                     (("laptop", 1.0),))[0]
    k = _kind(target_os, kind)
    cores = tuple(c for c in k.cores if max_cores is None or c[0] <= max_cores) or (min(k.cores),)
    w, h, _ = _pick(rng, k.screens)
    device: dict[str, Any] = {"kind": kind, "screen": {"width": w, "height": h}, "cores": _pick(rng, cores)[0]}
    pins = ENGINE_PINS[engine]
    device["gpu"] = _pick(rng, k.gpus)[0] if "gpu" in pins else None
    device["os_version"] = _pick(rng, OS_VERSIONS[target_os])[0] if "os_version" in pins else None
    return device


def _fits(target_os: str, kind: str, max_cores: int | None) -> bool:
    return max_cores is None or any(c <= max_cores for c, _ in CATALOG[target_os][kind].cores)


def normalize(engine: str, target_os: str, device: Any, *, max_cores: int | None = None) -> dict[str, Any]:
    """A device the caller chose, checked against the catalog. Raises DeviceError."""
    if engine not in ENGINE_PINS:
        raise DeviceError("engine", f"engine {engine!r} không hợp lệ")
    if not isinstance(device, dict):
        raise DeviceError("device", "cấu hình máy không hợp lệ")
    k = _kind(target_os, str(device.get("kind")))
    screen = device.get("screen") or {}
    try:
        w, h, cores = int(screen["width"]), int(screen["height"]), int(device["cores"])
    except (KeyError, TypeError, ValueError):
        raise DeviceError("device", "cấu hình máy thiếu màn hình hoặc số nhân CPU") from None
    if (w, h) not in {(sw, sh) for sw, sh, _ in k.screens}:
        raise DeviceError("screen", f"màn hình {w}×{h} không thuộc loại máy {k.label}")
    if cores not in {c for c, _ in k.cores}:
        raise DeviceError("cores", f"{cores} nhân không thuộc loại máy {k.label}")
    if max_cores is not None and cores > max_cores:
        raise DeviceError("cores", f"máy chạy hiện có tối đa {max_cores} nhân CPU, không giả lập được {cores} nhân")
    pins = ENGINE_PINS[engine]
    gpu = device.get("gpu")
    if "gpu" in pins:
        if gpu not in {g for g, _ in k.gpus}:
            raise DeviceError("gpu", f"GPU {gpu!r} không thuộc loại máy {k.label}")
    else:
        gpu = None
    os_version = device.get("os_version")
    if "os_version" in pins:
        if os_version not in {v for v, _, _ in OS_VERSIONS[target_os]}:
            raise DeviceError("os_version", f"phiên bản hệ điều hành {os_version!r} không hợp lệ")
    else:
        os_version = None
    return {"kind": device["kind"], "screen": {"width": w, "height": h}, "cores": cores, "gpu": gpu,
            "os_version": os_version}


def valid_os_version(target_os: str, version: str) -> bool:
    """Is this OS version one the engine may present for that platform?"""
    return version in {v for v, _, _ in OS_VERSIONS.get(target_os, ())}


def gpu_pair(target_os: str, key: str) -> tuple[str, str]:
    g = GPUS[target_os][key]
    return g.vendor, g.renderer


def presented(identity: Any) -> dict[str, Any]:
    """What an identity presents, in device terms (engine-specific payloads)."""
    payload = identity.payload
    if identity.engine == "shardx_chromium":
        # A ShardX identity *is* the captured device document: navigator/screen at top level.
        nav = payload.get("navigator") or {}
        screen = payload.get("screen") or {}
        return {"screen": {"width": screen.get("width"), "height": screen.get("height")},
                "cores": nav.get("hardware_concurrency"), "gpu": None,
                "gpu_renderer": (payload.get("webgl") or {}).get("renderer"),
                "os_version": nav.get("platform_version")}
    if identity.engine in ("aliasmode_chromium", "aliasmode_firefox", "chromaphore_chromium"):
        return {"screen": payload.get("screen") or {}, "cores": None, "gpu": None, "gpu_renderer": None,
                "os_version": None}
    persona = payload.get("persona") or {}
    screen = payload.get("screen") or {}
    return {"screen": {"width": screen.get("width"), "height": screen.get("height")},
            "cores": persona.get("hardware_concurrency"), "gpu": None, "gpu_renderer": None,
            "os_version": persona.get("platform_version")}


def mismatch(device: dict[str, Any] | None, identity: Any) -> str | None:
    """The first requested device value the identity does not present, or None."""
    if not device:
        return None
    got = presented(identity)
    pins = ENGINE_PINS.get(identity.engine, set())
    if got["screen"] != device["screen"]:
        return "screen"
    if "cores" in pins and got["cores"] != device["cores"]:
        return "cores"
    if "gpu" in pins and got["gpu"] != device.get("gpu"):
        return "gpu"
    # Only compare what the request actually pinned: a ShardX persona brings its own OS
    # version from the capture, and the form often leaves the field empty.
    if "os_version" in pins and device.get("os_version") and got["os_version"] != device["os_version"]:
        return "os_version"
    return None


def catalog() -> dict[str, Any]:
    """The catalog for the create form: kinds, options and labels per OS."""
    out: dict[str, Any] = {}
    for target_os, kinds in CATALOG.items():
        out[target_os] = {
            "kinds": [{"id": kid, "label": k.label, "hint": k.hint, "weight": KIND_WEIGHTS[kid],
                       "screens": [{"width": w, "height": h, "weight": wt} for w, h, wt in k.screens],
                       "cores": [{"value": c, "weight": wt} for c, wt in k.cores],
                       "gpus": [{"id": g, "weight": wt} for g, wt in k.gpus]} for kid, k in kinds.items()],
            "gpus": {key: {"label": g.label, "vendor": g.vendor, "renderer": g.renderer}
                     for key, g in GPUS[target_os].items()},
            "os_versions": [{"id": v, "label": label, "weight": wt} for v, label, wt in OS_VERSIONS[target_os]],
        }
    return {"os": out, "pins": {e: sorted(p) for e, p in ENGINE_PINS.items()}}
