"""ProfileHub Desktop Client (BitBrowser-style all-in-one launcher).

Starts a local reverse proxy + SPA server on 127.0.0.1:<port>, pairs the user's
PC automatically upon login (POST /api/v1/machines/pair-self), runs an embedded
WorkerDaemon (NativeRuntimeBackend) with locally installed antidetect engines,
and opens ProfileHub in a dedicated chromeless desktop window.

Usage:
    python -m profilehub.desktop_client
    python -m profilehub.desktop_client --server-url http://127.0.0.1:8080 --worker-url http://127.0.0.1:18081
    python -m profilehub.desktop_client --headless --port 19191
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import io
import json
import logging
import os
import platform
import shutil
import socket
import stat
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
import zipfile
from dataclasses import dataclass, field
from http.cookies import SimpleCookie
from pathlib import Path
from typing import Any, Callable

from aiohttp import ClientSession, ClientTimeout, DummyCookieJar, WSMsgType, web

from .agent import clock as clock_mod
from .agent.config import WorkerConfig
from .agent.journal import Journal
from .agent.native_backend import NativeRuntimeBackend, host_os, machine_arch
from .agent.worker import WorkerDaemon
from .coordinator.client import CoordinatorUnavailable, HttpCoordinator

log = logging.getLogger("profilehub.desktop_client")
DEFAULT_CAPACITY_SLOTS = 50

_HOP_BY_HOP = frozenset({
    "connection",
    "keep-alive",
    "proxy-authenticate",
    "proxy-authorization",
    "te",
    "trailers",
    "transfer-encoding",
    "upgrade",
    "content-encoding",
    "content-length",
    "host",
})


def default_state_dir() -> Path:
    env_state = os.environ.get("PROFILEHUB_CLIENT_STATE_DIR", "").strip()
    if env_state:
        return Path(env_state).expanduser()
    env_data = os.environ.get("PROFILEHUB_DATA_DIR", "").strip()
    if env_data:
        return Path(env_data).expanduser() / "client"
    if sys.platform == "win32":
        base = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
        return base / "ProfileHub" / "client"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "ProfileHub" / "client"
    return Path.home() / ".local" / "share" / "profilehub-client"


def _install_search_dirs() -> list[Path]:
    """Directories where a packaged install keeps client.defaults.json, web/ and engines/.

    After an Auto-Update `__file__` lives in <state>/updates/current/profilehub, so the
    install folder must also be found from the interpreter's location and the CWD."""
    dirs: list[Path] = []

    def _add(p: Path) -> None:
        if p not in dirs:
            dirs.append(p)

    here = Path(__file__).resolve()
    for idx in (3, 2, 1):
        if idx < len(here.parents):
            _add(here.parents[idx])
    try:
        exe_parents = Path(sys.executable).resolve().parents
    except (OSError, ValueError):
        exe_parents = []
    for idx in (1, 2, 3):
        if idx < len(exe_parents):
            _add(exe_parents[idx])
    _add(Path.cwd())
    return dirs


def find_bundled_defaults() -> Path | None:
    for base in _install_search_dirs():
        for rel in ("client.defaults.json", "_internal/client.defaults.json"):
            cand = base / rel
            if cand.is_file():
                return cand
    return None


def _read_json_dict(path: Path | None) -> dict[str, Any]:
    if path is None or not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


_LEGACY_VPS_HOSTS: tuple[str, ...] = ()


def _session_hash(ph_session: str | None) -> str | None:
    if not ph_session:
        return None
    return hashlib.sha256(ph_session.encode("utf-8")).hexdigest()[:16]


def load_client_config(state_dir: Path) -> dict[str, Any]:
    defaults = _read_json_dict(find_bundled_defaults())
    override = _read_json_dict(state_dir / "client.json")
    for key in ("server_url", "worker_url"):
        val = str(override.get(key) or "")
        if val and any(host in val for host in _LEGACY_VPS_HOSTS):
            override.pop(key, None)
    merged = dict(defaults)
    merged.update({k: v for k, v in override.items() if v is not None})
    return merged


def save_client_config(state_dir: Path, updates: dict[str, Any]) -> dict[str, Any]:
    state_dir.mkdir(parents=True, exist_ok=True)
    cfg_path = state_dir / "client.json"
    current = _read_json_dict(cfg_path)
    for k, v in updates.items():
        if v is None:
            current.pop(k, None)
        else:
            current[k] = v
    tmp = cfg_path.with_name(f".{cfg_path.name}.tmp")
    tmp.write_text(json.dumps(current, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, cfg_path)
    return load_client_config(state_dir)


def updates_dir(state_dir: Path) -> Path:
    return state_dir / "updates"


def active_update_dir(state_dir: Path) -> Path | None:
    """The immutable folder of the active self-update (updates/versions/<ver>), if any.

    Versions are never modified or deleted while running, so lazily imported modules
    cannot vanish under a live process."""
    upd = updates_dir(state_dir)
    ver = _read_json_dict(upd / "active.json").get("version")
    if ver:
        cand = upd / "versions" / str(ver)
        if (cand / "profilehub" / "__init__.py").is_file():
            return cand
    legacy = upd / "current"
    if (legacy / "profilehub" / "__init__.py").is_file():
        return legacy
    return None


def current_client_version(state_dir: Path) -> str | None:
    for name in ("active.json", "version.json"):
        ver_data = _read_json_dict(updates_dir(state_dir) / name)
        if ver_data.get("version"):
            return str(ver_data["version"])
    cfg = load_client_config(state_dir)
    if cfg.get("code_version"):
        return str(cfg["code_version"])
    return None


def cleanup_old_updates(state_dir: Path, keep: int = 2) -> None:
    """Remove stale update folders; call only at startup, before anything is imported lazily."""
    versions = updates_dir(state_dir) / "versions"
    if not versions.is_dir():
        return
    protected: set[str] = set()
    active = active_update_dir(state_dir)
    if active is not None:
        protected.add(active.name)
    for parent in Path(__file__).resolve().parents:
        if parent.parent == versions:
            protected.add(parent.name)
            break
    folders = sorted((p for p in versions.iterdir() if p.is_dir()), key=lambda p: p.stat().st_mtime, reverse=True)
    for idx, folder in enumerate(folders):
        if idx < keep or folder.name in protected:
            continue
        shutil.rmtree(folder, ignore_errors=True)


def check_and_apply_client_update(
    server_url: str,
    state_dir: Path,
    *,
    timeout_s: float = 10.0,
) -> dict[str, Any]:
    """Check /api/v1/client/version on the Control Plane; download, verify SHA-256, and stage if newer."""
    base = server_url.rstrip("/")
    cur_ver = current_client_version(state_dir)
    with urllib.request.urlopen(f"{base}/api/v1/client/version", timeout=timeout_s) as resp:
        meta = json.loads(resp.read().decode("utf-8"))
    remote_ver = str(meta.get("version") or "")
    expected_sha = str(meta.get("sha256") or "")
    bundle_rel = str(meta.get("bundle_url") or "/api/v1/client/bundle.zip")
    if not remote_ver or len(expected_sha) != 64:
        raise ValueError("Phản hồi phiên bản từ máy chủ không hợp lệ.")
    if cur_ver == remote_ver:
        return {"updated": False, "version": cur_ver, "remote_version": remote_ver}

    bundle_url = bundle_rel if bundle_rel.startswith(("http://", "https://")) else f"{base}{bundle_rel}"
    with urllib.request.urlopen(bundle_url, timeout=max(timeout_s, 30.0)) as resp:
        raw = resp.read()

    actual_sha = hashlib.sha256(raw).hexdigest()
    if actual_sha != expected_sha:
        raise ValueError(f"SHA-256 gói cập nhật không khớp ({actual_sha[:12]} != {expected_sha[:12]}).")

    upd_root = updates_dir(state_dir)
    staging = upd_root / "staging" / remote_ver
    shutil.rmtree(staging, ignore_errors=True)
    staging.mkdir(parents=True, exist_ok=True)
    staging_resolved = staging.resolve()

    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        for info in z.infolist():
            name = info.filename.replace("\\", "/")
            if not name.startswith("profilehub/") or name.startswith("/") or ".." in Path(name).parts:
                raise ValueError(f"Đường dẫn không an toàn trong gói cập nhật: {info.filename}")
            dest = (staging / name).resolve()
            if not dest.is_relative_to(staging_resolved):
                raise ValueError(f"Đường dẫn thoát thư mục đích: {info.filename}")
            if info.is_dir():
                dest.mkdir(parents=True, exist_ok=True)
            else:
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_bytes(z.read(info))

    if not (staging / "profilehub" / "__init__.py").is_file():
        shutil.rmtree(staging, ignore_errors=True)
        raise ValueError("Gói cập nhật thiếu profilehub/__init__.py")

    target_dir = upd_root / "versions" / remote_ver
    if not (target_dir / "profilehub" / "__init__.py").is_file():
        target_dir.parent.mkdir(parents=True, exist_ok=True)
        shutil.rmtree(target_dir, ignore_errors=True)  # a half-written leftover, never a running version
        os.replace(staging, target_dir)
    else:
        shutil.rmtree(staging, ignore_errors=True)

    stamp = json.dumps(
        {
            "version": remote_ver,
            "sha256": expected_sha,
            "updated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        },
        indent=2,
    ) + "\n"
    for name in ("version.json", "active.json"):
        tmp_ver = upd_root / f".{name}.tmp"
        tmp_ver.write_text(stamp, encoding="utf-8")
        os.replace(tmp_ver, upd_root / name)
    return {"updated": True, "version": remote_ver, "current_dir": str(target_dir)}


def mirror_legacy_current(state_dir: Path, active_dir: Path) -> None:
    """Keep updates/current equal to the active version.

    Launchers installed before versioned updates only look at updates/current. This runs at
    startup only, right before a relaunch, so it never swaps a folder a live process still
    imports from lazily."""
    upd = updates_dir(state_dir)
    current = upd / "current"
    if current.resolve() == active_dir.resolve():
        return
    tmp = upd / "current.tmp"
    shutil.rmtree(tmp, ignore_errors=True)
    shutil.copytree(active_dir, tmp)
    (tmp / ".ph-version").write_text(active_dir.name + "\n", encoding="utf-8")
    shutil.rmtree(current, ignore_errors=True)
    os.replace(tmp, current)


def _running_code_is_active(state_dir: Path, active_dir: Path) -> bool:
    root = Path(__file__).resolve().parents[1]
    if root == active_dir.resolve():
        return True
    legacy = (updates_dir(state_dir) / "current").resolve()
    if root == legacy:
        try:
            return (legacy / ".ph-version").read_text(encoding="utf-8").strip() == active_dir.name
        except OSError:
            # A legacy folder without a marker is the active one only when no versions exist yet.
            return active_dir.resolve() == legacy
    return False


def detect_repo_root() -> Path | None:
    """Walk up from this file to locate the workspace root containing .dev/engines or profilehub/web."""
    here = Path(__file__).resolve()
    for parent in here.parents:
        if (parent / ".dev" / "engines").is_dir() or (parent / "profilehub" / ".dev" / "engines").is_dir():
            return parent
        if (parent / "web" / "dist").is_dir() and (parent / "backend").is_dir():
            return parent
    return None


def _first_existing(patterns: list[Path]) -> Path | None:
    for p in patterns:
        if p.is_file():
            return p
    return None


def auto_detect_executables(repo_root: Path | None = None) -> dict[str, str]:
    """Discover locally installed antidetect browser executables across Windows and macOS."""
    root = repo_root if repo_root is not None else detect_repo_root()
    here = Path(__file__).resolve()
    search_roots: list[Path] = []

    def _add_root(cand: Path) -> None:
        if cand.is_dir() and cand not in search_roots:
            search_roots.append(cand)

    env_dir = os.environ.get("PROFILEHUB_ENGINES_DIR")
    if env_dir:
        _add_root(Path(env_dir).expanduser())

    # Packaged app locations (<install>/engines, <install>/_internal/engines, Contents/Resources/engines).
    for base in _install_search_dirs():
        _add_root(base / "engines")
        _add_root(base / "_internal" / "engines")

    if sys.platform == "win32":
        local_app = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
        _add_root(local_app / "ProfileHub" / "engines")
    elif sys.platform == "darwin":
        mac_app = Path.home() / "Library" / "Application Support" / "ProfileHub"
        _add_root(mac_app / "engines")
        _add_root(Path("/Applications"))

    if root is not None:
        for rel in (".dev/engines", "profilehub/.dev/engines"):
            _add_root(root / rel)

    found: dict[str, str] = {}
    for eng_root in search_roots:
        if "aliasmode_chromium" not in found:
            hits = (
                sorted(eng_root.glob("aliasmode-chromium-*/extracted/*/chrome.exe"))
                + sorted(eng_root.glob("aliasmode-chromium-*/extracted/*/*.app/Contents/MacOS/Chromium"))
                + sorted(eng_root.glob("aliasmode-chromium-*/extracted/*.app/Contents/MacOS/Chromium"))
                + sorted(eng_root.glob("aliasmode-chromium-*/**/chrome.exe"))
                + sorted(eng_root.glob("aliasmode-chromium-*/**/*.app/Contents/MacOS/Chromium"))
                + sorted(eng_root.glob("aliasmode-chromium-*/**/*.app/Contents/MacOS/Google Chrome"))
                + sorted(eng_root.glob("aliasmode-chromium-*/**/chrome"))
            )
            hit = _first_existing(hits)
            if hit:
                found["aliasmode_chromium"] = str(hit)

        if "aliasmode_firefox" not in found:
            hits = (
                sorted(eng_root.glob("aliasmode-firefox-*/extracted/aliasmode.exe"))
                + sorted(eng_root.glob("aliasmode-firefox-*/extracted/*.app/Contents/MacOS/aliasmode"))
                + sorted(eng_root.glob("aliasmode-firefox-*/**/aliasmode.exe"))
                + sorted(eng_root.glob("aliasmode-firefox-*/**/firefox.exe"))
                + sorted(eng_root.glob("aliasmode-firefox-*/**/*.app/Contents/MacOS/aliasmode"))
                + sorted(eng_root.glob("aliasmode-firefox-*/**/*.app/Contents/MacOS/firefox"))
            )
            hit = _first_existing(hits)
            if hit:
                found["aliasmode_firefox"] = str(hit)

        if "chromaphore_chromium" not in found:
            hits = (
                sorted(eng_root.glob("chromaphore-*/extracted/chrome.exe"))
                + sorted(eng_root.glob("chromaphore-*/**/chrome.exe"))
                + sorted(eng_root.glob("chromaphore-*/**/*.app/Contents/MacOS/Chromium"))
                + sorted(eng_root.glob("chromaphore-*/**/*.app/Contents/MacOS/Google Chrome"))
                + sorted(eng_root.glob("chromaphore-*/**/*.app/Contents/MacOS/Chromaphore"))
            )
            hit = _first_existing(hits)
            if hit:
                found["chromaphore_chromium"] = str(hit)

        if "fingerprint_chromium" not in found:
            hits = (
                sorted(eng_root.glob("fpc-*/**/chrome.exe"))
                + sorted(eng_root.glob("fpc-*/**/*.app/Contents/MacOS/Chromium"))
            )
            hit = _first_existing(hits)
            if hit:
                found["fingerprint_chromium"] = str(hit)

        if "shardx_chromium" not in found:
            hits = (
                sorted(eng_root.glob("shardx-*/**/chrome.exe"))
                + sorted(eng_root.glob("**/ShardX-Windows/chrome.exe"))
                + sorted(eng_root.glob("**/ShardX.app/Contents/MacOS/ShardX"))
            )
            hit = _first_existing(hits)
            if hit:
                found["shardx_chromium"] = str(hit)

    if "shardx_chromium" not in found:
        try:
            from .engines import provision

            verified = provision.installed_verified() or provision.bundled_executable()
            if verified is not None:
                found["shardx_chromium"] = str(verified)
        except Exception:  # noqa: BLE001
            pass

    return found


def pick_free_port(preferred: int = 0) -> int:
    if preferred > 0:
        return preferred
    # Keep a deterministic local origin across restarts so WebView2/WKWebView
    # cookies & localStorage persist cleanly; fall back to ephemeral port if busy.
    for candidate in (19240, 0):
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
                s.bind(("127.0.0.1", candidate))
                return int(s.getsockname()[1])
        except OSError:
            if candidate == 0:
                raise
    return 0


def _is_built_web_dir(cand: Path) -> bool:
    """A compiled dashboard has index.html but no package.json (that marks the Vite source folder)."""
    return (cand / "index.html").is_file() and not (cand / "package.json").is_file()


def find_web_dist(repo_root: Path | None = None) -> Path | None:
    env_web = os.environ.get("PROFILEHUB_WEB_DIR")
    if env_web:
        cand = Path(env_web).expanduser()
        if _is_built_web_dir(cand):
            return cand
    packaged = Path(__file__).resolve().parents[1] / "web"
    if _is_built_web_dir(packaged):
        return packaged
    root = repo_root if repo_root is not None else detect_repo_root()
    if root is not None:
        for cand in (root / "web" / "dist", root / "profilehub" / "web" / "dist"):
            if _is_built_web_dir(cand):
                return cand
    for base in _install_search_dirs():
        for sub in ("app/web", "_internal/app/web", "web"):
            cand = base / sub
            if _is_built_web_dir(cand):
                return cand
        for sub in ("web/dist", "profilehub/web/dist"):
            cand = base / sub
            if _is_built_web_dir(cand):
                return cand
    return None


def find_app_icon(repo_root: Path | None = None) -> Path | None:
    for base in _install_search_dirs():
        for rel in ("AppIcon.ico", "_internal/AppIcon.ico", "assets/AppIcon.ico"):
            cand = base / rel
            if cand.is_file():
                return cand
    root = repo_root if repo_root is not None else detect_repo_root()
    if root is not None:
        for cand in (root / "assets" / "AppIcon.ico", root / "profilehub" / "assets" / "AppIcon.ico"):
            if cand.is_file():
                return cand
    return None


def default_engines_dir() -> Path:
    env_engines = os.environ.get("PROFILEHUB_ENGINES_DIR", "").strip()
    if env_engines:
        return Path(env_engines).expanduser()
    env_data = os.environ.get("PROFILEHUB_DATA_DIR", "").strip()
    if env_data:
        return Path(env_data).expanduser() / "engines"
    if sys.platform == "win32":
        base = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
        return base / "ProfileHub" / "engines"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "ProfileHub" / "engines"
    return Path.home() / ".local" / "share" / "profilehub-engines"


def fetch_server_engine_items(server_url: str, token: str, os_name: str, arch: str) -> list[dict[str, Any]]:
    """Engine archives the Control Plane offers this OS/arch (empty when unreachable)."""
    url = f"{server_url.rstrip('/')}/api/v1/client/engines?os={urllib.parse.quote(os_name)}&arch={urllib.parse.quote(arch)}"
    req = urllib.request.Request(url, headers={"Authorization": f"Bearer {token}"})
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except Exception as exc:  # noqa: BLE001
        log.warning("Cannot list server engines: %s", exc)
        return []
    items = data.get("items") if isinstance(data, dict) else None
    return [i for i in (items or []) if isinstance(i, dict) and i.get("engine") and i.get("sha256")]


_ALIASMODE_CDN: dict[tuple[str, str], dict[str, Any]] = {
    ("windows", "amd64"): {
        "engine": "aliasmode_chromium",
        "version": "159.0.8154.34",
        "folder": "aliasmode-chromium-159",
        "sha256": "eb6eb8dc1f11d728f7e4546fefd3433e23e367878c203ab4f2099a41d113b9c3",
        "size": 214909917,
        "download_url": "https://github.com/aliasmode/aliasmode-chromium/releases/download/v159.0.8154.34-aliasmode.1/aliasmode-chromium-159.0.8154.34-windows-x64.zip",
    },
    ("macos", "arm64"): {
        "engine": "aliasmode_chromium",
        "version": "159.0.8154.34",
        "folder": "aliasmode-chromium-159",
        "sha256": "03e4fb374a39159ed83cfc8248cec119ad94cc5669d3f33a3e99aa5f1da2f04c",
        "size": 167691557,
        "download_url": "https://github.com/aliasmode/aliasmode-chromium/releases/download/v159.0.8154.34-aliasmode.1/aliasmode-chromium-159.0.8154.34-macos-arm64.zip",
    },
    ("macos", "amd64"): {
        "engine": "aliasmode_chromium",
        "version": "159.0.8154.34",
        "folder": "aliasmode-chromium-159",
        "sha256": "efb777e3dcaf9692bc6c79ff627b39380421ca18a0145631056bb2c65a2b7cd8",
        "size": 177481569,
        "download_url": "https://github.com/aliasmode/aliasmode-chromium/releases/download/v159.0.8154.34-aliasmode.1/aliasmode-chromium-159.0.8154.34-macos-x64.zip",
    },
}

_ALIASMODE_FIREFOX_CDN: dict[tuple[str, str], dict[str, Any]] = {
    ("windows", "amd64"): {
        "engine": "aliasmode_firefox",
        "version": "159.0-beta.43",
        "folder": "aliasmode-firefox-159",
        "sha256": "ef1558f2ed83c635a0813c648b0910a83936b7e082001402cb65e0631c3d3543",
        "download_url": "https://github.com/aliasmode/aliasmode-firefox/releases/download/aliasmode-runtime-159.0-beta.43-r1/aliasmode-159.0-beta.43-win.x86_64.zip",
    },
    ("macos", "arm64"): {
        "engine": "aliasmode_firefox",
        "version": "159.0-beta.43",
        "folder": "aliasmode-firefox-159",
        "sha256": "82b4d18b68eab2f21e59fe2db3f7626d4c6a7915f41a690ff8c591e293172287",
        "size": 159108846,
        "download_url": "https://github.com/aliasmode/aliasmode-firefox/releases/download/aliasmode-runtime-159.0-beta.43-r1/aliasmode-159.0-beta.43-mac.arm64.zip",
    },
    ("macos", "amd64"): {
        "engine": "aliasmode_firefox",
        "version": "159.0-beta.43",
        "folder": "aliasmode-firefox-159",
        "sha256": "ca4440c0f381539e92094ed9f37a3928a5c52dc02626ba9a8614d67fa3b4b660",
        "size": 167143088,
        "download_url": "https://github.com/aliasmode/aliasmode-firefox/releases/download/aliasmode-runtime-159.0-beta.43-r1/aliasmode-159.0-beta.43-mac.x86_64.zip",
    },
}


def aliasmode_cdn_item(os_name: str, arch: str) -> dict[str, Any] | None:
    item = _ALIASMODE_CDN.get((os_name, arch))
    return dict(item) if item is not None else None


def aliasmode_firefox_cdn_item(os_name: str, arch: str) -> dict[str, Any] | None:
    item = _ALIASMODE_FIREFOX_CDN.get((os_name, arch))
    return dict(item) if item is not None else None


def provision_server_engine_item(
    server_url: str,
    token: str,
    item: dict[str, Any],
    engines_root: Path,
    stop_event: threading.Event | None = None,
    *,
    progress_cb: Callable[[int, int, str], None] | None = None,
) -> None:
    """Download one engine archive from the Control Plane, verify SHA-256, unpack atomically."""
    folder = str(item["folder"])
    expected = str(item["sha256"])
    if not folder or "/" in folder or "\\" in folder or folder.startswith("."):
        raise ValueError(f"Tên thư mục nhân không hợp lệ: {folder!r}")
    dest = engines_root / folder
    extracted = dest / "extracted"
    marker = dest / "engine.json"
    if extracted.is_dir() and _read_json_dict(marker).get("sha256") == expected:
        return

    engines_root.mkdir(parents=True, exist_ok=True)
    rel = str(item.get("download_url") or "")
    base_url = server_url.rstrip("/")
    is_external = rel.startswith(("http://", "https://")) and not rel.startswith(base_url + "/")
    url = rel if rel.startswith(("http://", "https://")) else f"{base_url}{rel}"
    part = engines_root / f".dl-{folder}.part"
    h = hashlib.sha256()
    headers = {"User-Agent": "ProfileHub-Desktop/1.0"} if is_external else {"Authorization": f"Bearer {token}"}
    req = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=60) as resp, part.open("wb") as out:
            total = int(resp.headers.get("Content-Length") or item.get("size") or 0)
            downloaded = 0
            while True:
                if stop_event is not None and stop_event.is_set():
                    raise RuntimeError("Đã dừng tải nhân.")
                chunk = resp.read(1 << 20)
                if not chunk:
                    break
                h.update(chunk)
                out.write(chunk)
                downloaded += len(chunk)
                if progress_cb is not None:
                    try:
                        progress_cb(downloaded, total, "download")
                    except Exception:
                        pass
        if h.hexdigest() != expected:
            raise ValueError(f"SHA-256 gói nhân không khớp ({h.hexdigest()[:12]} != {expected[:12]}).")

        if progress_cb is not None:
            try:
                progress_cb(0, 0, "unpack")
            except Exception:
                pass
        partial = dest / "extracted.partial"
        shutil.rmtree(partial, ignore_errors=True)
        partial.mkdir(parents=True, exist_ok=True)
        partial_resolved = partial.resolve()
        with zipfile.ZipFile(part) as z:
            for info in z.infolist():
                name = info.filename.replace("\\", "/")
                if name.startswith("/") or ".." in Path(name).parts:
                    raise ValueError(f"Đường dẫn không an toàn trong gói nhân: {info.filename}")
                target = (partial / name).resolve()
                if not target.is_relative_to(partial_resolved):
                    raise ValueError(f"Đường dẫn thoát thư mục đích: {info.filename}")
                if info.is_dir():
                    target.mkdir(parents=True, exist_ok=True)
                    continue
                full_mode = (info.external_attr >> 16) & 0o177777
                if stat.S_ISLNK(full_mode):
                    link_target = z.read(info).decode("utf-8", "strict").rstrip("\x00")
                    if (
                        not link_target
                        or link_target.startswith("/")
                        or not (target.parent / link_target).resolve().is_relative_to(partial_resolved)
                    ):
                        raise ValueError(f"Symlink không an toàn trong gói nhân: {info.filename} -> {link_target!r}")
                    target.parent.mkdir(parents=True, exist_ok=True)
                    if target.is_symlink() or target.exists():
                        target.unlink()
                    os.symlink(link_target, target)
                    continue
                target.parent.mkdir(parents=True, exist_ok=True)
                with z.open(info) as src, target.open("wb") as dst:
                    shutil.copyfileobj(src, dst, 1 << 20)
                mode = full_mode & 0o777
                if mode:
                    try:
                        os.chmod(target, mode)
                    except OSError:
                        pass
        shutil.rmtree(extracted, ignore_errors=True)
        os.replace(partial, extracted)
        if sys.platform == "darwin":
            try:
                subprocess.run(
                    ["xattr", "-dr", "com.apple.quarantine", str(extracted)],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    check=False,
                )
            except OSError:
                pass
        marker.write_text(
            json.dumps({"engine": item.get("engine"), "version": item.get("version"), "sha256": expected}, indent=1) + "\n",
            encoding="utf-8",
        )
    finally:
        part.unlink(missing_ok=True)
        shutil.rmtree(dest / "extracted.partial", ignore_errors=True)


@dataclass
class AgentState:
    state: str = "idle"  # idle | provisioning | pairing | running | stopping | error
    worker_id: str | None = None
    operator_id: str | None = None
    operator_name: str | None = None
    session_hash: str | None = None
    engines: list[str] = field(default_factory=list)
    error: str | None = None
    progress_pct: int | None = None
    progress_label: str | None = None


class EmbeddedAgentManager:
    """Manages pairing and lifecycle of the embedded WorkerDaemon for the logged-in user."""

    def __init__(
        self,
        *,
        server_url: str,
        worker_url_override: str | None,
        state_dir: Path,
        executables: dict[str, str],
        capacity_slots: int = DEFAULT_CAPACITY_SLOTS,
        auto_provision: bool = True,
    ) -> None:
        self.server_url = server_url.rstrip("/")
        self.worker_url_override = worker_url_override.rstrip("/") if worker_url_override else None
        self.state_dir = state_dir
        self.executables = executables
        self.capacity_slots = max(1, min(200, int(capacity_slots)))
        self.auto_provision = auto_provision
        self._lock = threading.RLock()
        self._status = AgentState()
        self._stop_event: threading.Event | None = None
        self._thread: threading.Thread | None = None
        self._daemon: Any = None
        self._pair_lock = asyncio.Lock()

    def open_progress(self, profile_id: str) -> dict[str, Any]:
        if not profile_id:
            return {"active": False}
        with self._lock:
            daemon = self._daemon
        if daemon is None:
            return {"active": False}
        getter = getattr(daemon.backend, "get_launch_progress", None)
        if getter is None:
            return {"active": False}
        data = getter(profile_id)
        if not isinstance(data, dict) or (time.time() - float(data.get("updated_at") or 0)) > 120:
            return {"active": False}
        return {"active": True, **data}

    def matches_session(self, sess_hash: str | None) -> bool:
        with self._lock:
            if not sess_hash:
                return True
            if self._status.state in ("idle", "error", "stopping"):
                return False
            return self._status.session_hash is None or self._status.session_hash == sess_hash

    def invalidate_for_auth_change(self) -> None:
        with self._lock:
            if self._thread is None:
                self._status = AgentState(state="idle")

    async def stop_locked(self) -> None:
        async with self._pair_lock:
            await asyncio.to_thread(self.stop)

    def update_capacity_slots(self, slots: int) -> None:
        clamped = max(1, min(200, int(slots)))
        with self._lock:
            self.capacity_slots = clamped
            daemon = self._daemon
        if daemon is not None:
            try:
                from dataclasses import replace as _dc_replace

                daemon.cfg = _dc_replace(daemon.cfg, capacity_slots=clamped)
            except Exception:  # noqa: BLE001
                pass
            try:
                digests = daemon.backend.image_digests()
                cpu_count = daemon.backend.cpu_count() if hasattr(daemon.backend, "cpu_count") else None
                daemon.coord.report_images(daemon.cfg.worker_id, digests, clamped, cpu_count)
            except Exception as exc:  # noqa: BLE001
                log.warning("Failed to report updated capacity_slots=%s: %s", clamped, exc)

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            return {
                "is_desktop_client": True,
                "state": self._status.state,
                "worker_id": self._status.worker_id,
                "operator_id": self._status.operator_id,
                "operator_name": self._status.operator_name,
                "engines": list(self._status.engines),
                "detected_executables": sorted(self.executables.keys()),
                "error": self._status.error,
                "progress_pct": self._status.progress_pct,
                "progress_label": self._status.progress_label,
                "server_url": self.server_url,
                "capacity_slots": self.capacity_slots,
                "client_version": current_client_version(self.state_dir),
            }

    async def ensure_started_for_cookies(self, http: ClientSession, cookies: dict[str, str]) -> dict[str, Any]:
        """Inspect /auth/me with caller cookies; pair-self and boot embedded WorkerDaemon."""
        if not cookies.get("ph_session"):
            return self.snapshot()

        async with self._pair_lock:
            try:
                timeout = ClientTimeout(total=15)
                async with http.get(f"{self.server_url}/api/v1/auth/me", cookies=cookies, timeout=timeout) as resp:
                    if resp.status != 200:
                        if resp.status in (401, 403):
                            await asyncio.to_thread(self.stop)
                        return self.snapshot()
                    me = await resp.json()

                op = me.get("operator") if isinstance(me.get("operator"), dict) else me
                mfa = me.get("mfa") if isinstance(me.get("mfa"), dict) else {}
                if mfa.get("required") and not mfa.get("passed"):
                    return self.snapshot()

                op_id = str(op.get("id") or "")
                op_name = str(op.get("name") or "")
                if not op_id:
                    return self.snapshot()
                sess_hash = _session_hash(cookies.get("ph_session"))

                with self._lock:
                    if self._status.operator_id == op_id and self._status.state in ("pairing", "provisioning", "running"):
                        self._status.session_hash = sess_hash
                        return self.snapshot()

                await asyncio.to_thread(self.stop)

                with self._lock:
                    self._status = AgentState(
                        state="pairing",
                        operator_id=op_id,
                        operator_name=op_name,
                        session_hash=sess_hash,
                        engines=sorted(self.executables.keys()),
                    )

                headers: dict[str, str] = {"Content-Type": "application/json"}
                if cookies.get("ph_csrf"):
                    headers["X-CSRF-Token"] = cookies["ph_csrf"]

                payload = {
                    "hostname": platform.node() or "pc",
                    "arch": machine_arch(),
                    "os": host_os(),
                    "rotate": True,
                }
                async with http.post(
                    f"{self.server_url}/api/v1/machines/pair-self",
                    json=payload,
                    cookies=cookies,
                    headers=headers,
                    timeout=timeout,
                ) as pair_resp:
                    if pair_resp.status not in (200, 201):
                        body_text = await pair_resp.text()
                        with self._lock:
                            self._status = AgentState(
                                state="error",
                                operator_id=op_id,
                                operator_name=op_name,
                                error=f"pair_self failed ({pair_resp.status}): {body_text[:200]}",
                            )
                        return self.snapshot()
                    pair_data = await pair_resp.json()

                worker_id = str(pair_data["worker_id"])
                token = str(pair_data["token"])
                coord_url = self.worker_url_override or str(pair_data.get("worker_api_url") or "http://127.0.0.1:18081")

                tokens_dir = self.state_dir / "tokens"
                tokens_dir.mkdir(parents=True, exist_ok=True)
                token_file = tokens_dir / f"{worker_id}.token"
                token_file.write_text(token + "\n", encoding="utf-8")
                try:
                    os.chmod(token_file, 0o600)
                except OSError:
                    pass

                worker_state_dir = self.state_dir / "workers" / worker_id
                worker_state_dir.mkdir(parents=True, exist_ok=True)

                cfg = WorkerConfig(
                    worker_id=worker_id,
                    worker_class=f"desktop-{host_os()}-{machine_arch()}",
                    arch=machine_arch(),
                    coordinator_url=coord_url,
                    token_file=token_file,
                    state_dir=worker_state_dir,
                    backend="native",
                    executables=dict(self.executables),
                    window="normal",
                    deployment=os.environ.get("PROFILEHUB_DEPLOYMENT", "dev"),
                    capacity_slots=self.capacity_slots,
                    checkpoint_every_s=300,
                    preflight_url=os.environ.get("PROFILEHUB_PREFLIGHT_URL", "https://api.ipify.org?format=json"),
                    preflight_scope=os.environ.get("PROFILEHUB_PREFLIGHT_SCOPE", "production"),
                )

                stop_event = threading.Event()
                thread = threading.Thread(
                    target=self._run_worker_thread,
                    args=(cfg, token, op_id, op_name, sess_hash, stop_event),
                    name=f"ph-agent-{worker_id}",
                    daemon=True,
                )
                with self._lock:
                    self._stop_event = stop_event
                    self._thread = thread
                    self._status.worker_id = worker_id
                thread.start()
                return self.snapshot()
            except Exception as exc:  # noqa: BLE001
                log.exception("Failed to pair/start embedded desktop worker: %s", exc)
                with self._lock:
                    self._status = AgentState(state="error", error=str(exc))
                return self.snapshot()

    def _run_worker_thread(
        self,
        cfg: WorkerConfig,
        token: str,
        op_id: str,
        op_name: str,
        sess_hash: str | None,
        stop_event: threading.Event,
    ) -> None:
        try:
            server_items: list[dict[str, Any]] = []
            if self.auto_provision and not self.executables and not stop_event.is_set():
                # Nothing runnable on this PC yet: get ONE engine first so the machine can go
                # online quickly; everything else is installed in the background afterwards.
                def _set_progress(done: int, total: int, phase: str) -> None:
                    with self._lock:
                        if phase == "unpack":
                            self._status.progress_pct = 99
                            self._status.progress_label = "Giải nén nhân…"
                        elif total > 0:
                            pct = min(99, max(0, int(done * 100 / total)))
                            self._status.progress_pct = pct
                            self._status.progress_label = f"Tải nhân {pct}%"
                        else:
                            self._status.progress_pct = None
                            self._status.progress_label = f"Tải nhân {done // (1024 * 1024)} MB"

                with self._lock:
                    self._status.state = "provisioning"
                    self._status.error = None
                    self._status.progress_pct = 0
                    self._status.progress_label = "Tải nhân 0%"
                first_error: str | None = None
                found: dict[str, str] = {}

                # Priority 1: Aliasmode Chromium 159 from official GitHub Releases CDN.
                cdn_item = aliasmode_cdn_item(host_os(), machine_arch())
                if cdn_item is not None and not stop_event.is_set():
                    try:
                        log.info("No local browser engine found; provisioning Aliasmode 159 from GitHub CDN...")
                        provision_server_engine_item(
                            self.server_url,
                            token,
                            cdn_item,
                            default_engines_dir(),
                            stop_event,
                            progress_cb=_set_progress,
                        )
                        found = auto_detect_executables(detect_repo_root())
                    except Exception as exc:  # noqa: BLE001
                        first_error = f"aliasmode_chromium: {exc}"
                        log.warning("Aliasmode CDN provisioning failed (%s); falling back to server engines...", exc)

                # Priority 2: Fall back to Control Plane server engines (Aliasmode first).
                if not found and not stop_event.is_set():
                    server_items = fetch_server_engine_items(self.server_url, token, host_os(), machine_arch())
                    prio = {"aliasmode_chromium": 0, "aliasmode_firefox": 1}
                    for item in sorted(server_items, key=lambda i: prio.get(str(i.get("engine") or ""), 2)):
                        try:
                            log.info("Downloading engine %s from the server...", item.get("engine"))
                            provision_server_engine_item(
                                self.server_url,
                                token,
                                item,
                                default_engines_dir(),
                                stop_event,
                                progress_cb=_set_progress,
                            )
                            break
                        except Exception as exc:  # noqa: BLE001
                            first_error = f"{item.get('engine')}: {exc}"
                            log.warning("Server engine download failed: %s", first_error)
                    found = auto_detect_executables(detect_repo_root())

                # Priority 3: Fall back to ShardX R2 CDN if both Aliasmode sources failed.
                if not found and not stop_event.is_set():
                    try:
                        from .engines import provision

                        shardx = provision.installed_verified() or provision.bundled_executable()
                        if shardx is None:
                            log.info("Aliasmode provisioning unavailable; falling back to ShardX CDN...")
                            shardx = provision.ensure_engine(progress_cb=_set_progress, stop_event=stop_event)
                        found["shardx_chromium"] = str(shardx)
                    except Exception as exc:  # noqa: BLE001
                        first_error = str(exc)
                        log.warning("ShardX CDN provisioning failed: %s", exc)

                if found:
                    self.executables.update(found)
                    cfg.executables.update(found)
                elif first_error:
                    with self._lock:
                        self._status.error = f"Không tải được nhân trình duyệt tự động: {first_error}"
                        self._status.progress_pct = None
                        self._status.progress_label = None

            if stop_event.is_set():
                return

            coord = HttpCoordinator(cfg.coordinator_url, token)
            clock = clock_mod.ClockMap(clock_mod.local_worker_clock, samples=9)
            backend = NativeRuntimeBackend(cfg, coord)
            journal = Journal(cfg.state_dir / "journal")
            daemon = WorkerDaemon(cfg, coord, backend, clock=clock, journal=journal)

            while not stop_event.is_set():
                try:
                    daemon.boot()
                    break
                except CoordinatorUnavailable as exc:
                    log.warning("worker coordinator unavailable (%s), retrying...", exc)
                    stop_event.wait(2.0)

            if stop_event.is_set():
                return

            digests = sorted(backend.image_digests().keys())
            with self._lock:
                self._status = AgentState(
                    state="running",
                    worker_id=cfg.worker_id,
                    operator_id=op_id,
                    operator_name=op_name,
                    session_hash=sess_hash,
                    engines=digests,
                    progress_pct=None,
                    progress_label=None,
                )
            log.info("Embedded desktop worker %s running with engines=%s", cfg.worker_id, digests)
            if self.auto_provision:
                threading.Thread(
                    target=self._provision_extra_engines,
                    args=(server_items, token, cfg, coord, backend, stop_event),
                    name=f"ph-engines-{cfg.worker_id}",
                    daemon=True,
                ).start()
            with self._lock:
                self._daemon = daemon
            try:
                daemon.run(stop_event)
            finally:
                with self._lock:
                    if self._daemon is daemon:
                        self._daemon = None
        except Exception as exc:  # noqa: BLE001
            log.exception("Embedded desktop worker crashed: %s", exc)
            with self._lock:
                self._status = AgentState(
                    state="error",
                    worker_id=cfg.worker_id,
                    operator_id=op_id,
                    operator_name=op_name,
                    session_hash=sess_hash,
                    error=str(exc),
                )

    def _provision_extra_engines(
        self,
        server_items: list[dict[str, Any]],
        token: str,
        cfg: WorkerConfig,
        coord: Any,
        backend: Any,
        stop_event: threading.Event,
    ) -> None:
        """Install every remaining engine in the background and register each one live."""

        def _register() -> dict[str, str]:
            found = auto_detect_executables(detect_repo_root())
            self.executables.update(found)
            cfg.executables.update(found)
            try:
                digests = backend.image_digests()
                coord.report_images(cfg.worker_id, digests, cfg.capacity_slots, backend.cpu_count())
                with self._lock:
                    if self._stop_event is stop_event:
                        self._status.engines = sorted(digests.keys())
                return digests
            except Exception as exc:  # noqa: BLE001
                log.warning("Reporting engines failed: %s", exc)
                return {}

        current_digests = backend.image_digests()

        # Priority 1: Ensure default Aliasmode 159 is installed via GitHub CDN first.
        if not stop_event.is_set() and "aliasmode_chromium" not in current_digests:
            cdn_item = aliasmode_cdn_item(host_os(), machine_arch())
            if cdn_item is not None:
                try:
                    log.info("Provisioning Aliasmode 159 in background from GitHub CDN...")
                    provision_server_engine_item(self.server_url, token, cdn_item, default_engines_dir(), stop_event)
                    current_digests = _register() or current_digests
                except Exception as exc:  # noqa: BLE001
                    log.warning("Aliasmode CDN background provisioning failed: %s", exc)

        # Priority 2: Ensure Aliasmode Firefox 159 is installed via GitHub CDN.
        if not stop_event.is_set() and "aliasmode_firefox" not in current_digests:
            ff_item = aliasmode_firefox_cdn_item(host_os(), machine_arch())
            if ff_item is not None:
                try:
                    log.info("Provisioning Aliasmode Firefox 159 in background from GitHub CDN...")
                    provision_server_engine_item(self.server_url, token, ff_item, default_engines_dir(), stop_event)
                    current_digests = _register() or current_digests
                except Exception as exc:  # noqa: BLE001
                    log.warning("Aliasmode Firefox CDN background provisioning failed: %s", exc)

        # Priority 3: Remaining Control Plane engines (Aliasmode Chromium / Firefox first).
        if not server_items and not stop_event.is_set():
            server_items = fetch_server_engine_items(self.server_url, token, host_os(), machine_arch())

        prio = {"aliasmode_chromium": 0, "aliasmode_firefox": 1}
        for item in sorted(server_items, key=lambda i: prio.get(str(i.get("engine") or ""), 2)):
            if stop_event.is_set():
                return
            if item.get("engine") in current_digests:
                continue
            try:
                log.info("Downloading engine %s from the server...", item.get("engine"))
                provision_server_engine_item(self.server_url, token, item, default_engines_dir(), stop_event)
                current_digests = _register() or current_digests
            except Exception as exc:  # noqa: BLE001
                log.warning("Server engine %s failed: %s", item.get("engine"), exc)

        # Priority 3: ShardX in background for existing ShardX profiles.
        if not stop_event.is_set() and "shardx_chromium" not in current_digests:
            try:
                from .engines import provision

                shardx = (
                    provision.installed_verified()
                    or provision.bundled_executable()
                    or provision.ensure_engine(stop_event=stop_event)
                )
                self.executables["shardx_chromium"] = str(shardx)
                cfg.executables["shardx_chromium"] = str(shardx)
                current_digests = _register() or current_digests
            except Exception as exc:  # noqa: BLE001
                log.warning("ShardX provisioning failed: %s", exc)

    def stop(self) -> None:
        with self._lock:
            ev = self._stop_event
            th = self._thread
            daemon = self._daemon
            self._stop_event = None
            self._thread = None
            self._daemon = None
            if ev is not None:
                self._status.state = "stopping"
                ev.set()
        if daemon is not None:
            try:
                daemon.shutdown_running(timeout_s=45.0)
            except Exception as exc:  # noqa: BLE001 - best-effort clean save on exit
                log.warning("Stopping active profiles during client exit failed: %s", exc)
        if th is not None and th.is_alive():
            th.join(timeout=5.0)
        with self._lock:
            if self._thread is None:
                self._status = AgentState(state="idle")

    async def stop_locked(self) -> None:
        async with self._pair_lock:
            await asyncio.to_thread(self.stop)


def _extract_cookies(request: web.Request, set_cookie_headers: list[str]) -> dict[str, str]:
    merged = dict(request.cookies)
    for raw in set_cookie_headers:
        jar: SimpleCookie[str] = SimpleCookie()
        jar.load(raw)
        for name, morsel in jar.items():
            if morsel.value == "" or morsel.get("max-age") == "0":
                merged.pop(name, None)
            else:
                merged[name] = morsel.value
    return merged


def _rewrite_set_cookie_for_http(raw: str) -> str:
    # Local desktop proxy serves http://127.0.0.1:<port>; strip Secure so browser sends cookies back.
    parts = [p.strip() for p in raw.split(";")]
    kept = [p for p in parts if p.lower() != "secure"]
    return "; ".join(kept)


def is_allowed_local_origin(origin: str | None, local_origin: str) -> bool:
    if not origin:
        return True
    return origin.rstrip("/") == local_origin.rstrip("/")


def build_proxy_app(
    *,
    manager: EmbeddedAgentManager,
    local_port: int,
    server_url: str,
    ui_dir: Path | None,
    ui_url: str | None,
    remote_ui: bool = True,
) -> web.Application:
    local_origin = f"http://127.0.0.1:{local_port}"
    server_base = server_url.rstrip("/")

    async def on_startup(app: web.Application) -> None:
        app["http_client"] = ClientSession(auto_decompress=True, cookie_jar=DummyCookieJar())

    async def on_cleanup(app: web.Application) -> None:
        await app["http_client"].close()
        await asyncio.to_thread(manager.stop)

    @web.middleware
    async def local_origin_guard(request: web.Request, handler: Any) -> web.StreamResponse:
        if request.method not in ("GET", "HEAD", "OPTIONS"):
            origin = request.headers.get("Origin")
            if not is_allowed_local_origin(origin, local_origin):
                return web.json_response(
                    {"error": {"code": "bad_origin", "message": "Nguồn yêu cầu cục bộ không hợp lệ."}},
                    status=403,
                )
        return await handler(request)

    app = web.Application(middlewares=[local_origin_guard], client_max_size=64 * 1024 * 1024)
    app["server_base"] = server_base
    app.on_startup.append(on_startup)
    app.on_cleanup.append(on_cleanup)

    async def desktop_status(_request: web.Request) -> web.Response:
        return web.json_response(manager.snapshot(), headers={"Cache-Control": "no-store"})

    async def desktop_open_progress(request: web.Request) -> web.Response:
        profile_id = request.query.get("profile_id", "").strip()
        return web.json_response(manager.open_progress(profile_id), headers={"Cache-Control": "no-store"})

    async def desktop_reconnect(request: web.Request) -> web.Response:
        http: ClientSession = request.app["http_client"]
        status = await manager.ensure_started_for_cookies(http, dict(request.cookies))
        return web.json_response(status, headers={"Cache-Control": "no-store"})

    async def desktop_config(request: web.Request) -> web.Response:
        try:
            body = await request.json()
        except Exception:
            return web.json_response(
                {"error": {"code": "bad_json", "message": "Dữ liệu cấu hình không hợp lệ."}},
                status=400,
            )
        if not isinstance(body, dict):
            return web.json_response(
                {"error": {"code": "bad_config", "message": "Dữ liệu cấu hình không hợp lệ."}},
                status=400,
            )

        has_server = "server_url" in body and body.get("server_url") is not None
        raw_slots = body.get("capacity_slots", body.get("slots"))
        has_slots = ("capacity_slots" in body or "slots" in body) and raw_slots is not None
        if not has_server and not has_slots:
            return web.json_response(
                {"error": {"code": "bad_config", "message": "Cần cung cấp server_url hoặc capacity_slots."}},
                status=400,
            )

        updates: dict[str, Any] = {}
        new_url: str | None = None
        if has_server:
            new_url = str(body.get("server_url") or "").strip().rstrip("/")
            if not (new_url.startswith("http://") or new_url.startswith("https://")):
                return web.json_response(
                    {"error": {"code": "bad_server_url", "message": "Địa chỉ máy chủ phải bắt đầu bằng http:// hoặc https://"}},
                    status=400,
                )
            updates["server_url"] = new_url

        new_slots: int | None = None
        if has_slots:
            try:
                if isinstance(raw_slots, bool):
                    raise ValueError("bool")
                new_slots = int(raw_slots)
            except (TypeError, ValueError):
                return web.json_response(
                    {"error": {"code": "bad_capacity_slots", "message": "Số slot phải là số nguyên từ 1 đến 200."}},
                    status=400,
                )
            if not 1 <= new_slots <= 200:
                return web.json_response(
                    {"error": {"code": "bad_capacity_slots", "message": "Số slot phải từ 1 đến 200."}},
                    status=400,
                )
            updates["slots"] = new_slots

        save_client_config(manager.state_dir, updates)
        if new_url is not None and new_url != manager.server_url:
            request.app["server_base"] = new_url
            manager.server_url = new_url
            await asyncio.to_thread(manager.stop)
        if new_slots is not None:
            await asyncio.to_thread(manager.update_capacity_slots, new_slots)
        return web.json_response(manager.snapshot(), headers={"Cache-Control": "no-store"})

    async def desktop_check_update(request: web.Request) -> web.Response:
        try:
            res = await asyncio.to_thread(
                check_and_apply_client_update,
                request.app["server_base"],
                manager.state_dir,
            )
            return web.json_response(
                {**res, "client_version": current_client_version(manager.state_dir)},
                headers={"Cache-Control": "no-store"},
            )
        except Exception as exc:  # noqa: BLE001
            return web.json_response(
                {"error": {"code": "update_failed", "message": str(exc)}},
                status=502,
            )

    async def _proxy_ws(request: web.Request) -> web.WebSocketResponse:
        ws_server = web.WebSocketResponse()
        await ws_server.prepare(request)
        parsed = urllib.parse.urlsplit(request.app["server_base"])
        ws_scheme = "wss" if parsed.scheme == "https" else "ws"
        target_ws_url = f"{ws_scheme}://{parsed.netloc}{request.rel_url}"
        http: ClientSession = request.app["http_client"]
        headers: dict[str, str] = {}
        if request.headers.get("Cookie"):
            headers["Cookie"] = request.headers["Cookie"]

        async with http.ws_connect(target_ws_url, headers=headers) as ws_client:
            async def c2s() -> None:
                async for msg in ws_server:
                    if msg.type == WSMsgType.TEXT:
                        await ws_client.send_str(msg.data)
                    elif msg.type == WSMsgType.BINARY:
                        await ws_client.send_bytes(msg.data)
                    elif msg.type == WSMsgType.CLOSE:
                        await ws_client.close()

            async def s2c() -> None:
                async for msg in ws_client:
                    if msg.type == WSMsgType.TEXT:
                        await ws_server.send_str(msg.data)
                    elif msg.type == WSMsgType.BINARY:
                        await ws_server.send_bytes(msg.data)
                    elif msg.type == WSMsgType.CLOSE:
                        await ws_server.close()

            await asyncio.gather(c2s(), s2c(), return_exceptions=True)
        return ws_server

    async def proxy_api(request: web.Request) -> web.StreamResponse:
        if request.headers.get("Upgrade", "").lower() == "websocket":
            return await _proxy_ws(request)

        http: ClientSession = request.app["http_client"]
        target = f"{request.app['server_base']}{request.rel_url}"
        fwd_headers = {
            k: v
            for k, v in request.headers.items()
            if k.lower() not in _HOP_BY_HOP and k.lower() != "origin"
        }
        # Tell the server which machine this click comes from: "Mở" runs the browser here.
        try:
            req_sess_hash = _session_hash(request.cookies.get("ph_session"))
            if (
                request.method == "POST"
                and request.path.startswith("/api/v1/profiles/")
                and request.path.endswith("/open")
                and req_sess_hash
            ):
                if not manager.matches_session(req_sess_hash) or manager.snapshot().get("state") in ("idle", "error"):
                    await manager.ensure_started_for_cookies(http, dict(request.cookies))
                for _ in range(60):
                    cur = manager.snapshot()
                    if cur.get("state") == "running" and manager.matches_session(req_sess_hash):
                        break
                    if cur.get("state") == "error":
                        break
                    await asyncio.sleep(0.25)
            snap = manager.snapshot()
            if snap.get("state") == "running" and snap.get("worker_id") and manager.matches_session(req_sess_hash):
                fwd_headers["X-ProfileHub-Worker-Id"] = str(snap["worker_id"])
        except Exception:  # noqa: BLE001
            pass
        body = await request.read() if request.can_read_body else None

        try:
            upstream_cm = http.request(
                request.method,
                target,
                headers=fwd_headers,
                data=body,
                allow_redirects=False,
            )
            upstream = await upstream_cm.__aenter__()
        except Exception as exc:  # noqa: BLE001
            log.warning("Upstream %s unreachable: %s: %s", target, type(exc).__name__, exc)
            return web.json_response(
                {
                    "error": {
                        "code": "upstream_unreachable",
                        "message": f"Không kết nối được tới máy chủ {request.app['server_base']}: {type(exc).__name__}",
                    }
                },
                status=502,
            )

        try:
            resp_body = await upstream.read()
            resp = web.Response(status=upstream.status, body=resp_body)
            set_cookies = upstream.headers.getall("Set-Cookie", [])
            for k, v in upstream.headers.items():
                kl = k.lower()
                if kl in _HOP_BY_HOP or kl == "set-cookie":
                    continue
                resp.headers.add(k, v)
            for sc in set_cookies:
                resp.headers.add("Set-Cookie", _rewrite_set_cookie_for_http(sc))

            path = request.path
            if upstream.status == 200 and path in ("/api/v1/auth/login", "/api/v1/auth/mfa/verify", "/api/v1/auth/mfa/confirm"):
                manager.invalidate_for_auth_change()
                merged_cookies = _extract_cookies(request, set_cookies)
                if merged_cookies.get("ph_session"):
                    asyncio.create_task(manager.ensure_started_for_cookies(http, merged_cookies))
            elif upstream.status == 200 and path == "/api/v1/auth/me":
                merged_cookies = _extract_cookies(request, set_cookies)
                if merged_cookies.get("ph_session"):
                    asyncio.create_task(manager.ensure_started_for_cookies(http, merged_cookies))
            elif path == "/api/v1/auth/logout" and upstream.status < 400:
                manager.invalidate_for_auth_change()
                asyncio.create_task(manager.stop_locked())
            return resp
        except Exception as exc:  # noqa: BLE001
            log.warning("Upstream %s read failed: %s: %s", target, type(exc).__name__, exc)
            return web.json_response(
                {"error": {"code": "upstream_unreachable", "message": f"Máy chủ phản hồi lỗi: {type(exc).__name__}"}},
                status=502,
            )
        finally:
            upstream.release()

    async def serve_spa(request: web.Request) -> web.StreamResponse:
        if ui_url:
            http: ClientSession = request.app["http_client"]
            target = f"{ui_url.rstrip('/')}{request.rel_url}"
            fwd_headers = {
                k: v for k, v in request.headers.items() if k.lower() not in _HOP_BY_HOP
            }
            async with http.request(request.method, target, headers=fwd_headers, allow_redirects=False) as up:
                data = await up.read()
                resp = web.Response(status=up.status, body=data)
                for k, v in up.headers.items():
                    if k.lower() in _HOP_BY_HOP:
                        continue
                    if k.lower() == "content-type":
                        resp.headers[k] = v
                    else:
                        resp.headers.add(k, v)
                return resp

        if remote_ui and request.method in ("GET", "HEAD"):
            http = request.app["http_client"]
            target = f"{request.app['server_base']}{request.rel_url}"
            fwd_headers = {
                k: v for k, v in request.headers.items() if k.lower() not in _HOP_BY_HOP
            }
            try:
                async with http.request(
                    request.method,
                    target,
                    headers=fwd_headers,
                    allow_redirects=False,
                    timeout=ClientTimeout(total=10),
                ) as up:
                    if up.status < 500:
                        ct = (up.headers.get("Content-Type") or "").lower()
                        is_asset = "." in request.path.rsplit("/", 1)[-1]
                        if is_asset or up.status == 200:
                            data = await up.read()
                            resp = web.Response(status=up.status, body=data)
                            for k, v in up.headers.items():
                                kl = k.lower()
                                if kl in _HOP_BY_HOP or (kl == "cache-control" and "text/html" in ct):
                                    continue
                                if kl == "content-type":
                                    resp.headers[k] = v
                                else:
                                    resp.headers.add(k, v)
                            if "text/html" in ct:
                                resp.headers["Cache-Control"] = "no-cache, no-store, must-revalidate"
                            return resp
            except Exception:  # noqa: BLE001 - offline or server unreachable: fall back to bundled web/dist
                pass

        assert ui_dir is not None
        rel = request.path.lstrip("/")
        candidate = (ui_dir / rel).resolve()
        root_resolved = ui_dir.resolve()
        if rel and str(candidate).startswith(str(root_resolved)) and candidate.is_file():
            return web.FileResponse(candidate)
        return web.FileResponse(
            ui_dir / "index.html",
            headers={"Cache-Control": "no-cache, no-store, must-revalidate"},
        )

    app.router.add_get("/__desktop/status", desktop_status)
    app.router.add_get("/__desktop/open-progress", desktop_open_progress)
    app.router.add_post("/__desktop/reconnect", desktop_reconnect)
    app.router.add_post("/__desktop/config", desktop_config)
    app.router.add_post("/__desktop/check-update", desktop_check_update)
    app.router.add_route("*", "/api/{tail:.*}", proxy_api)
    app.router.add_route("*", "/{tail:.*}", serve_spa)
    return app


def _find_chromium_app_browser() -> str | None:
    if sys.platform == "win32":
        candidates = [
            Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")) / "Microsoft" / "Edge" / "Application" / "msedge.exe",
            Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Microsoft" / "Edge" / "Application" / "msedge.exe",
            Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Google" / "Chrome" / "Application" / "chrome.exe",
            Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")) / "Google" / "Chrome" / "Application" / "chrome.exe",
            Path(os.environ.get("LOCALAPPDATA", "")) / "Google" / "Chrome" / "Application" / "chrome.exe",
        ]
        for p in candidates:
            if p.is_file():
                return str(p)
    elif sys.platform == "darwin":
        candidates = [
            Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"),
            Path("/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge"),
        ]
        for p in candidates:
            if p.is_file():
                return str(p)
    for name in ("msedge", "google-chrome", "chromium", "chromium-browser"):
        hit = shutil.which(name)
        if hit:
            return hit
    return None


def _launch_native_or_app_window(url: str, state_dir: Path, browser_only: bool) -> None:
    if browser_only:
        webbrowser.open(url)
        try:
            while True:
                time.sleep(1.0)
        except KeyboardInterrupt:
            return

    try:
        import webview  # type: ignore[import-not-found]
    except ImportError:
        webview = None

    if webview is not None:
        if sys.platform == "win32":
            try:
                import ctypes

                ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("ProfileHub.Desktop")
            except Exception:  # noqa: BLE001
                pass
        ico = find_app_icon()
        webview.create_window("ProfileHub", url, width=1440, height=900, min_size=(1024, 680), text_select=True)
        webview_dir = state_dir / "webview_data"
        webview_dir.mkdir(parents=True, exist_ok=True)
        start_kw: dict[str, Any] = {"private_mode": False, "storage_path": str(webview_dir)}
        if ico is not None:
            start_kw["icon"] = str(ico)
        try:
            webview.start(**start_kw)
        except TypeError:
            start_kw.pop("icon", None)
            try:
                webview.start(**start_kw)
            except TypeError:
                webview.start()
        return

    browser_exe = _find_chromium_app_browser()
    if browser_exe is not None:
        shell_profile = state_dir / "_shell_profile"
        shell_profile.mkdir(parents=True, exist_ok=True)
        proc = subprocess.Popen(
            [
                browser_exe,
                f"--app={url}",
                f"--user-data-dir={shell_profile}",
                "--window-size=1440,900",
                "--no-first-run",
                "--no-default-browser-check",
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        try:
            proc.wait()
        except KeyboardInterrupt:
            proc.terminate()
        return

    webbrowser.open(url)
    try:
        while True:
            time.sleep(1.0)
    except KeyboardInterrupt:
        return


def _start_server_thread(app: web.Application, port: int, ready_ev: threading.Event, holder: dict[str, Any]) -> threading.Thread:
    def runner_fn() -> None:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        runner = web.AppRunner(app, access_log=None)
        loop.run_until_complete(runner.setup())
        site = web.TCPSite(runner, "127.0.0.1", port)
        loop.run_until_complete(site.start())
        holder["loop"] = loop
        holder["runner"] = runner
        ready_ev.set()
        try:
            loop.run_forever()
        finally:
            loop.run_until_complete(runner.cleanup())
            loop.close()

    th = threading.Thread(target=runner_fn, name="ph-desktop-http", daemon=True)
    th.start()
    return th


def _configure_logging_and_stdio(state_dir: Path) -> None:
    log_path = state_dir / "app.log"
    if sys.stdout is None:
        sys.stdout = open(log_path, "a", encoding="utf-8")
    if sys.stderr is None:
        sys.stderr = open(log_path, "a", encoding="utf-8")
    handlers: list[logging.Handler] = [logging.FileHandler(log_path, encoding="utf-8")]
    if getattr(sys.stderr, "isatty", lambda: False)() or os.environ.get("PROFILEHUB_CONSOLE_LOG") == "1":
        handlers.append(logging.StreamHandler(sys.stderr))
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s", handlers=handlers, force=True)


def _check_server_health(server_url: str) -> bool:
    url = f"{server_url.rstrip('/')}/api/v1/health"
    try:
        with urllib.request.urlopen(url, timeout=5) as resp:
            return resp.status == 200
    except Exception:  # noqa: BLE001
        return False


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="ProfileHub Desktop Client")
    parser.add_argument("--server-url", default=None)
    parser.add_argument("--worker-url", default=None)
    parser.add_argument("--ui-url", default=os.environ.get("PROFILEHUB_UI_URL"))
    parser.add_argument("--port", type=int, default=0)
    parser.add_argument("--state-dir", type=Path, default=default_state_dir())
    parser.add_argument("--slots", type=int, default=None)
    parser.add_argument("--headless", action="store_true", help="Run local proxy + agent without opening a window")
    parser.add_argument("--browser", action="store_true", help="Open in default web browser instead of app window")
    parser.add_argument("--check", action="store_true", help="Print diagnostics JSON and exit")
    parser.add_argument("--no-auto-update", action="store_true", help="Skip startup client code update check")
    parser.add_argument("--local-ui", action="store_true", help="Serve bundled UI instead of live server UI")
    args = parser.parse_args(argv)

    state_dir = args.state_dir.expanduser()
    state_dir.mkdir(parents=True, exist_ok=True)
    _configure_logging_and_stdio(state_dir)
    try:
        cleanup_old_updates(state_dir)
    except Exception as exc:  # noqa: BLE001 - housekeeping must never block startup
        log.warning("Update cleanup skipped: %s", exc)

    file_cfg = load_client_config(state_dir)
    server_url = (
        args.server_url
        or os.environ.get("PROFILEHUB_SERVER_URL")
        or str(file_cfg.get("server_url") or "")
        or "http://127.0.0.1:8080"
    ).rstrip("/")
    worker_url = args.worker_url or os.environ.get("PROFILEHUB_WORKER_API_URL") or file_cfg.get("worker_url")
    slots = max(1, min(200, int(args.slots if args.slots is not None else (file_cfg.get("slots") or DEFAULT_CAPACITY_SLOTS))))

    repo_root = detect_repo_root()
    should_auto_update = (
        not args.check
        and not args.no_auto_update
        and (
            repo_root is None
            or find_bundled_defaults() is not None
            or os.environ.get("PROFILEHUB_FORCE_AUTO_UPDATE") == "1"
        )
    )
    if should_auto_update:
        upd: dict[str, Any] = {}
        try:
            upd = check_and_apply_client_update(server_url, state_dir, timeout_s=8.0)
        except Exception as exc:  # noqa: BLE001 - network down or server unavailable: continue with installed code
            log.warning("Auto-update check skipped: %s", exc)
        try:
            active = active_update_dir(state_dir)
            needs_relaunch = bool(upd.get("updated")) or (
                active is not None and not _running_code_is_active(state_dir, active)
            )
            if needs_relaunch and active is not None:
                log.info("Switching to client code %s; relaunching...", active.name)
                if active.parent.name == "versions":
                    mirror_legacy_current(state_dir, active)
                if not _read_json_dict(state_dir / "client.json").get("server_url"):
                    save_client_config(state_dir, {"server_url": server_url})
                env = os.environ.copy()
                cur_pp = env.get("PYTHONPATH", "")
                new_dir = str(active)
                env["PYTHONPATH"] = f"{new_dir}{os.pathsep}{cur_pp}" if cur_pp else new_dir
                orig_args = list(argv if argv is not None else sys.argv[1:])
                if "--server-url" not in orig_args:
                    orig_args = ["--server-url", server_url, *orig_args]
                relaunch_args = [sys.executable, "-m", "profilehub.desktop_client", "--no-auto-update", *orig_args]
                if sys.platform == "win32":
                    subprocess.Popen(relaunch_args, env=env)
                    return 0
                os.execve(sys.executable, relaunch_args, env)
        except Exception as exc:  # noqa: BLE001
            log.warning("Relaunch into updated code skipped: %s", exc)

    ui_dir = None if args.ui_url else find_web_dist(repo_root)
    ui_url = args.ui_url
    if ui_dir is None and not ui_url:
        ui_url = "http://127.0.0.1:5173"

    executables = auto_detect_executables(repo_root)

    if args.check:
        try:
            import webview  # type: ignore[import-not-found]
            has_webview = True
        except Exception:  # noqa: BLE001
            has_webview = False
        try:
            import playwright  # type: ignore[import-not-found]
            has_playwright = True
        except Exception:  # noqa: BLE001
            has_playwright = False
        report = {
            "platform": sys.platform,
            "arch": machine_arch(),
            "python": sys.version.split()[0],
            "pywebview": has_webview,
            "playwright": has_playwright,
            "ui_dir": str(ui_dir) if ui_dir else None,
            "server_url": server_url,
            "state_dir": str(state_dir),
            "engines": sorted(executables.keys()),
            "server_health_ok": _check_server_health(server_url),
        }
        print(json.dumps(report, indent=2), flush=True)
        return 0

    port = pick_free_port(args.port)
    manager = EmbeddedAgentManager(
        server_url=server_url,
        worker_url_override=str(worker_url) if worker_url else None,
        state_dir=state_dir,
        executables=executables,
        capacity_slots=slots,
    )
    app = build_proxy_app(
        manager=manager,
        local_port=port,
        server_url=server_url,
        ui_dir=ui_dir,
        ui_url=ui_url,
        remote_ui=not args.local_ui,
    )

    ready = threading.Event()
    holder: dict[str, Any] = {}
    server_thread = _start_server_thread(app, port, ready, holder)
    ready.wait(timeout=10.0)

    local_url = f"http://127.0.0.1:{port}"
    print(json.dumps({
        "url": local_url,
        "port": port,
        "server_url": server_url,
        "engines": sorted(executables.keys()),
        "ui_mode": "dist" if ui_dir else f"proxy:{ui_url}",
    }), flush=True)

    try:
        if args.headless:
            while True:
                time.sleep(1.0)
        else:
            _launch_native_or_app_window(local_url, state_dir, browser_only=args.browser)
    except KeyboardInterrupt:
        pass
    finally:
        manager.stop()
        loop = holder.get("loop")
        if loop is not None:
            loop.call_soon_threadsafe(loop.stop)
        server_thread.join(timeout=5.0)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
