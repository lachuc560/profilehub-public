"""Make an upgraded install behave like a fresh one (review 20/11, item 3).

Inno Setup copies the new bundle over the old folders; files the new bundle no longer
ships stay behind. On the Windows VM that left `pywebview-2.1.dist-info` next to
`pywebview-6.2.1.dist-info`, and `importlib.metadata` then reported 2.1 inside a bundle
that shipped 6.2.1 — a version nobody could trust.

`[InstallDelete]` is supposed to handle this, but a silent upgrade measured on the VM
did not delete the tree (verified with /LOGLEVEL=verbose). So the bundle cleans itself,
before any third-party import happens: one version per project, the highest wins.
"""
from __future__ import annotations

import os
import re
import shutil
import sys
from pathlib import Path

# The project part may contain dashes (psycopg-binary); the version starts at the last
# dash followed by a digit.
_DIST = re.compile(r"^(?P<name>.+?)-(?P<version>\d[^-]*)(?:\.dist-info|\.egg-info)$")


def _version_key(version: str) -> tuple:
    return tuple(int(part) if part.isdigit() else part for part in re.split(r"[.\-+]", version))


def prune_stale_distributions(site_packages: Path) -> list[str]:
    """Delete older metadata directories of a project that also ships a newer one."""
    if not site_packages.is_dir():
        return []
    found: dict[str, list[tuple[tuple, Path]]] = {}
    for entry in site_packages.iterdir():
        match = _DIST.match(entry.name)
        if match is None or not entry.is_dir():
            continue
        key = match.group("name").lower().replace("-", "_")
        found.setdefault(key, []).append((_version_key(match.group("version")), entry))
    removed: list[str] = []
    for entries in found.values():
        if len(entries) < 2:
            continue
        entries.sort(key=lambda item: item[0], reverse=True)
        for _, stale in entries[1:]:
            try:
                shutil.rmtree(stale)
                removed.append(stale.name)
            except OSError:
                pass  # read-only or in use: never block the app for metadata
    return removed


def site_packages_dir() -> Path | None:
    for base in sys.path:
        if base and base.endswith("site-packages") and Path(base).is_dir():
            return Path(base)
    return None


def prune_once() -> list[str]:
    """Idempotent, cheap enough to run on every start (a few dozen directories)."""
    if os.environ.get("PROFILEHUB_NO_PRUNE"):
        return []
    target = site_packages_dir()
    return prune_stale_distributions(target) if target else []
