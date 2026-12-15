"""In-memory deterministic bundle builder for Desktop Client self-updates.

Packages the ``profilehub`` Python package (`.py`, `.sql`, `.html`, `.json`)
with fixed zip timestamps and SHA-256 versioning so Desktop Clients can verify
and apply code updates automatically on startup without reinstalling.
"""

from __future__ import annotations

import hashlib
import io
import os
import threading
import zipfile
from dataclasses import dataclass
from pathlib import Path

_INCLUDE_SUFFIXES = frozenset({".py", ".sql", ".html", ".json"})
_SKIP_PARTS = frozenset({"__pycache__", "tests", ".pytest_cache"})
_FIXED_ZIP_DATE = (2026, 1, 1, 0, 0, 0)


@dataclass(frozen=True)
class EngineArchive:
    engine: str
    os_name: str
    arch: str
    version: str
    folder: str
    path: Path
    filename: str
    size: int
    sha256: str


# (engine, os, arch) -> (folder glob, archive globs)
_ENGINE_SOURCES: dict[tuple[str, str, str], tuple[str, tuple[str, ...]]] = {
    ("aliasmode_chromium", "windows", "amd64"): ("aliasmode-chromium-*", ("*windows-x64*.zip",)),
    ("aliasmode_firefox", "windows", "amd64"): ("aliasmode-firefox-*", ("*win*x86_64*.zip", "*win*.zip")),
    ("aliasmode_chromium", "macos", "arm64"): ("aliasmode-chromium-*", ("*mac*arm64*.zip", "*darwin*arm64*.zip")),
    ("aliasmode_firefox", "macos", "arm64"): ("aliasmode-firefox-*", ("*mac*.zip", "*darwin*.zip")),
}

_SHA_CACHE: dict[tuple[str, int, int], str] = {}
_SHA_LOCK = threading.Lock()


def _engine_search_roots() -> list[Path]:
    roots: list[Path] = []
    env = os.environ.get("PROFILEHUB_ENGINES_DIR")
    if env:
        roots.append(Path(env).expanduser())
    here = Path(__file__).resolve()
    for idx in (3, 2):
        if idx < len(here.parents):
            roots.append(here.parents[idx] / ".dev" / "engines")
    return [r for i, r in enumerate(roots) if r.is_dir() and r not in roots[:i]]


def _file_sha256(path: Path) -> str:
    st = path.stat()
    key = (str(path), st.st_size, st.st_mtime_ns)
    with _SHA_LOCK:
        cached = _SHA_CACHE.get(key)
    if cached:
        return cached
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    digest = h.hexdigest()
    with _SHA_LOCK:
        _SHA_CACHE[key] = digest
    return digest


def _engine_version(engine: str) -> str:
    if engine == "aliasmode_chromium":
        from ..engines.aliasmode_chromium import BROWSER_VERSION
    elif engine == "aliasmode_firefox":
        from ..engines.aliasmode_firefox import BROWSER_VERSION
    else:
        return ""
    return BROWSER_VERSION


def get_engine_archive(engine: str, os_name: str, arch: str) -> EngineArchive | None:
    source = _ENGINE_SOURCES.get((engine, os_name, arch))
    if source is None:
        return None
    folder_glob, archive_globs = source
    for root in _engine_search_roots():
        for folder in sorted(root.glob(folder_glob)):
            if not folder.is_dir():
                continue
            for pattern in archive_globs:
                for archive in sorted(folder.glob(pattern)):
                    if archive.is_file():
                        return EngineArchive(
                            engine=engine,
                            os_name=os_name,
                            arch=arch,
                            version=_engine_version(engine),
                            folder=folder.name,
                            path=archive,
                            filename=archive.name,
                            size=archive.stat().st_size,
                            sha256=_file_sha256(archive),
                        )
    return None


def list_engine_archives(os_name: str, arch: str) -> list[EngineArchive]:
    out: list[EngineArchive] = []
    for engine, src_os, src_arch in _ENGINE_SOURCES:
        if src_os == os_name and src_arch == arch:
            found = get_engine_archive(engine, os_name, arch)
            if found is not None:
                out.append(found)
    return out


@dataclass(frozen=True)
class ClientBundle:
    version: str
    sha256: str
    size: int
    data: bytes


_CACHE_LOCK = threading.Lock()
_CACHED_KEY: tuple[tuple[str, int, int], ...] | None = None
_CACHED_BUNDLE: ClientBundle | None = None


def _package_root() -> Path:
    return Path(__file__).resolve().parents[1]


def _collect_files(root: Path) -> list[tuple[Path, str]]:
    items: list[tuple[Path, str]] = []
    for path in sorted(root.rglob("*")):
        if not path.is_file():
            continue
        rel = path.relative_to(root)
        if any(part in _SKIP_PARTS for part in rel.parts):
            continue
        if path.suffix.lower() not in _INCLUDE_SUFFIXES:
            continue
        items.append((path, f"profilehub/{rel.as_posix()}"))
    items.sort(key=lambda pair: pair[1])
    return items


def build_bundle(root: Path | None = None) -> ClientBundle:
    pkg_root = root or _package_root()
    files = _collect_files(pkg_root)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as z:
        for src, arcname in files:
            info = zipfile.ZipInfo(arcname, date_time=_FIXED_ZIP_DATE)
            info.external_attr = (0o100644 & 0xFFFF) << 16
            info.compress_type = zipfile.ZIP_DEFLATED
            z.writestr(info, src.read_bytes())
    raw = buf.getvalue()
    digest = hashlib.sha256(raw).hexdigest()
    return ClientBundle(
        version=digest[:16],
        sha256=digest,
        size=len(raw),
        data=raw,
    )


def get_bundle() -> ClientBundle:
    global _CACHED_KEY, _CACHED_BUNDLE
    pkg_root = _package_root()
    files = _collect_files(pkg_root)
    key = tuple((arc, p.stat().st_size, p.stat().st_mtime_ns) for p, arc in files)
    with _CACHE_LOCK:
        if _CACHED_BUNDLE is not None and _CACHED_KEY == key:
            return _CACHED_BUNDLE
        bundle = build_bundle(pkg_root)
        _CACHED_KEY = key
        _CACHED_BUNDLE = bundle
        return bundle
