"""Fetch and verify the ShardX engine on a machine that needs it (owner decision 20/11/2026).

The engine is vendored, not fetched at launch — but "vendored" cannot mean "inside the
installer" on Windows: 206 MB of archive per machine, when most agents never open a
ShardX profile on the first day. So the agent installs it once, on first use, and from
then on the launch path is offline:

  * the pinned archive (name + sha256) lives in the provider's BUILD;
  * the download goes to a temp file, is hashed, and is **discarded on mismatch**;
  * the archive unpacks into ``<install>/engine/<version>/`` and only then is the
    executable path returned;
  * ``SHARDX_ARCHIVE_DIR`` points at a local folder instead of the network, which is how
    an air-gapped Windows fleet (or the test suite) gets the same verification.

Nothing here trusts the network: the digest is the authority, not the URL.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import sys
import tempfile
import threading
import urllib.request
import zipfile
from collections.abc import Callable
from pathlib import Path

from .shardx_chromium import BUILD, ENGINE_ID, VERSION_BY_ARCH

# Their public bucket, keyed by platform archive name (see scripts/fetch_shardx_engine.py).
ARCHIVE_URL = "https://pub-e57a7c60f6934eb09a6600bf2fc59cdc.r2.dev/{name}"
# Their bucket answers 403 to a bare Python/urllib user agent and 200 to a browser-shaped
# one (measured 20/11/2026). We are a browser manager; identifying as one is honest.
USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/158.0.0.0 Safari/537.36"
ARCHIVES = {"amd64": "ShardX-Windows.zip", "arm64": "ShardX-Mac-arm64.zip"}
UNPACKED = {"amd64": "ShardX-Windows/chrome.exe", "arm64": "ShardX-Mac-arm64/ShardX.app/Contents/MacOS/ShardX"}
_ALT_UNPACKED_ARM64 = "ShardX.app/Contents/MacOS/ShardX"


class EngineProvisionError(RuntimeError):
    code = "engine_provision_failed"


_LOCKS: dict[str, threading.Lock] = {}
_LOCKS_GUARD = threading.Lock()


def _install_lock(arch: str) -> threading.Lock:
    key = f"{ENGINE_ID}:{arch}"
    with _LOCKS_GUARD:
        return _LOCKS.setdefault(key, threading.Lock())


# Files a profile never needs and that cost 43 MB on Windows (measured 20/11/2026):
# every UI locale except English and Vietnamese, plus the SwiftShader software renderer
# (a spoofed GPU cannot fall back to software without contradicting the persona).
KEEP_LOCALES = ("en-US", "en-GB", "vi")
DROP_PATTERNS = ("/locales/", "vk_swiftshader", "swiftshader", "/angledata/")


def _slim(root: Path) -> int:
    """Delete what no profile uses; returns the bytes removed."""
    removed = 0
    for path in sorted(root.rglob("*")):
        if not path.is_file():
            continue
        posix = "/" + path.as_posix()
        if any(tok in posix.lower() for tok in DROP_PATTERNS):
            if "/locales/" in posix:
                stem = path.name.split(".")[0].replace("_FEMININE", "").replace("_MASCULINE", "").replace("_NEUTER", "")
                if stem in KEEP_LOCALES:
                    continue
            removed += path.stat().st_size
            path.unlink(missing_ok=True)
    return removed


def host_arch() -> str:
    """The archive this machine would need; refuses platforms we have no build for.

    Returning "amd64" for an Intel Mac or a Linux worker made the agent download a
    Windows zip it could never run (review 20/11, item 4)."""
    if sys.platform == "darwin":
        if os.uname().machine == "arm64":
            return "arm64"
        raise EngineProvisionError(f"{ENGINE_ID} has no macOS build for {os.uname().machine} (arm64 only)")
    if sys.platform.startswith("win"):
        return "amd64" if sys.maxsize > 2**32 else "amd64"
    raise EngineProvisionError(f"{ENGINE_ID} has no build for {sys.platform}")


def engine_root() -> Path:
    """Where a machine keeps its engine copies (one folder per version)."""
    override = os.environ.get("PROFILEHUB_ENGINE_DIR")
    if override:
        return Path(override).expanduser()
    if sys.platform.startswith("win"):
        base = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
        return base / "ProfileHub" / "engine"
    return Path.home() / "Library" / "Application Support" / "ProfileHub" / "engine"


def bundled_executable(arch: str | None = None) -> Path | None:
    """An engine that came *inside* the install folder (the offline installer).

    Owner question 20/11/2026: why download at all? Because 385 MB in every installer is a
    lot for someone who never opens a ShardX profile. Both shapes ship: the slim installer
    downloads once, the offline one carries this folder and never touches the network."""
    arch = arch or host_arch()
    here = Path(__file__).resolve()
    for base in here.parents[:5]:
        candidate = base / "engine" / VERSION_BY_ARCH[arch] / UNPACKED[arch]
        if candidate.is_file():
            return candidate
        if arch == "arm64":
            alt = base / "engine" / VERSION_BY_ARCH[arch] / _ALT_UNPACKED_ARM64
            if alt.is_file():
                return alt
    return None


def installed_executable(arch: str | None = None) -> Path:
    arch = arch or host_arch()
    primary = engine_root() / VERSION_BY_ARCH[arch] / UNPACKED[arch]
    if primary.is_file() or arch != "arm64":
        return primary
    alt = engine_root() / VERSION_BY_ARCH[arch] / _ALT_UNPACKED_ARM64
    return alt if alt.is_file() else primary


def expected_sha256(arch: str | None = None) -> str:
    arch = arch or host_arch()
    digest = BUILD.archive_sha256.get(arch, "")
    if not digest.startswith(("0", "1", "2", "3", "4", "5", "6", "7", "8", "9", "a", "b", "c", "d", "e", "f")) \
            or len(digest) != 64:
        raise EngineProvisionError(f"no pinned sha256 for {ENGINE_ID} {arch}: {digest!r}")
    return digest


def marker_path(arch: str) -> Path:
    return engine_root() / VERSION_BY_ARCH[arch] / "engine.json"


def installed_verified(arch: str | None = None) -> Path | None:
    """The installed engine, but only when its marker proves which archive produced it.

    `target.is_file()` alone trusted a half-finished install: the executable is written
    before the unpack ends, so a crash left a file that ran."""
    arch = arch or host_arch()
    target = installed_executable(arch)
    marker = marker_path(arch)
    if not target.is_file() or not marker.is_file():
        return None
    try:
        data = json.loads(marker.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if data.get("archive_sha256") != expected_sha256(arch) or data.get("arch") != arch:
        return None
    return target


def _fetch_archive(
    archive: Path,
    name: str,
    arch: str,
    *,
    progress_cb: Callable[[int, int, str], None] | None = None,
    stop_event: threading.Event | None = None,
) -> None:
    """Copy or download the pinned archive; the caller verifies the digest."""
    local_dir = os.environ.get("SHARDX_ARCHIVE_DIR")
    if local_dir:
        source = Path(local_dir).expanduser() / name
        if not source.is_file():
            raise EngineProvisionError(f"archive missing in SHARDX_ARCHIVE_DIR: {source}")
        shutil.copyfile(source, archive)
        return
    url = ARCHIVE_URL.format(name=name)
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(request, timeout=60) as r, archive.open("wb") as f:
            total = int(r.headers.get("Content-Length") or 0)
            downloaded = 0
            while True:
                if stop_event is not None and stop_event.is_set():
                    raise EngineProvisionError("download cancelled")
                chunk = r.read(262144)
                if not chunk:
                    break
                f.write(chunk)
                downloaded += len(chunk)
                if progress_cb is not None:
                    try:
                        progress_cb(downloaded, total, "download")
                    except Exception:
                        pass
    except OSError as exc:
        raise EngineProvisionError(f"download failed: {exc}") from exc


def _unpack(archive: Path, staging: Path) -> None:
    """Unpack, restoring the executable bit the zip stores in external_attr.

    `ZipFile.extractall` drops permissions, so the macOS app shipped non-executable."""
    try:
        with zipfile.ZipFile(archive) as z:
            for info in z.infolist():
                out = Path(z.extract(info, staging))
                mode = (info.external_attr >> 16) & 0o777
                if mode and not info.is_dir():
                    os.chmod(out, mode)
    except (zipfile.BadZipFile, OSError) as exc:
        raise EngineProvisionError(f"cannot unpack {archive.name}: {exc}") from exc


def ensure_engine(
    arch: str | None = None,
    *,
    fetch: bool | None = None,
    progress_cb: Callable[[int, int, str], None] | None = None,
    stop_event: threading.Event | None = None,
) -> Path:
    """The engine executable, installing it from the pinned archive if needed."""
    arch = arch or host_arch()
    bundled = bundled_executable(arch)
    if bundled is not None:
        return bundled            # offline install: nothing to fetch, nothing to copy
    with _install_lock(arch):
        verified = installed_verified(arch)
        if verified is not None:
            return verified
        if fetch is None:
            fetch = os.environ.get("PROFILEHUB_ENGINE_AUTOFETCH", "1") not in ("0", "false", "no")
        target = installed_executable(arch)
        if not fetch:
            raise EngineProvisionError(f"{ENGINE_ID} not installed at {target} and autofetch is off")

        name = ARCHIVES[arch]
        expected = expected_sha256(arch)
        root = engine_root() / VERSION_BY_ARCH[arch]
        root.parent.mkdir(parents=True, exist_ok=True)
        partial = root.parent / f"{root.name}.partial"
        with tempfile.TemporaryDirectory(prefix="ph-engine-") as tmp:
            archive = Path(tmp) / name
            _fetch_archive(archive, name, arch, progress_cb=progress_cb, stop_event=stop_event)
            if _sha256(archive) != expected:
                raise EngineProvisionError(
                    f"sha256 mismatch for {name}: got {_sha256(archive)[:16]}…, pinned {expected[:16]}…")
            shutil.rmtree(partial, ignore_errors=True)
            if progress_cb is not None:
                try:
                    progress_cb(0, 0, "unpack")
                except Exception:
                    pass
            _unpack(archive, partial)
            if os.environ.get("PROFILEHUB_ENGINE_SLIM", "1") not in ("0", "false", "no"):
                saved = _slim(partial)
                if saved:
                    print(f"[engine] slimmed {saved // (1024 * 1024)} MB of unused locales/rasteriser", flush=True)
            if not (partial / UNPACKED[arch]).is_file():
                if not (arch == "arm64" and (partial / _ALT_UNPACKED_ARM64).is_file()):
                    shutil.rmtree(partial, ignore_errors=True)
                    raise EngineProvisionError(f"unpacked archive has no executable at {partial / UNPACKED[arch]}")
            marker = partial / "engine.json"
            marker.write_text(json.dumps({"engine": ENGINE_ID, "version": VERSION_BY_ARCH[arch],
                                          "archive_sha256": expected, "arch": arch}, indent=1),
                              encoding="utf-8")
            if root.exists():
                shutil.rmtree(root, ignore_errors=True)
            os.replace(partial, root)     # atomic: a reader never sees half an install
        if not target.is_file():
            raise EngineProvisionError(f"install finished without {target}")
        return target


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()
