"""Build scripts must refuse an artifact whose hash does not match (review 20/11, item 3)."""
from __future__ import annotations

import hashlib
import importlib.util
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


def load(script: str):
    spec = importlib.util.spec_from_file_location(script.replace(".py", ""), ROOT / "scripts" / script)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def test_the_windows_build_refuses_a_tampered_python_archive(tmp_path):
    mod = load("build_app_windows.py")
    bad = tmp_path / "python.zip"
    bad.write_bytes(b"not the interpreter")
    with pytest.raises(SystemExit) as exc:
        mod.verify_sha256(bad, "0" * 64, "Python")
    assert "sha256" in str(exc.value)


def test_the_pinned_python_hash_matches_the_cached_archive(tmp_path):
    mod = load("build_app_windows.py")
    cached = ROOT / "build" / "cache" / f"python-{mod.PY_VERSION}-embed-amd64.zip"
    if not cached.exists():
        pytest.skip("python archive not cached on this machine")
    assert hashlib.sha256(cached.read_bytes()).hexdigest() == mod.PY_SHA256


def test_extras_do_not_become_character_classes():
    """`psycopg[binary]` used to glob as a character class and matched nothing."""
    mod = load("build_app_windows.py")
    assert mod._project("psycopg[binary]") == "psycopg"
    assert mod._project("requests[socks]") == "requests"
    assert mod._project("python-multipart") == "python_multipart"


def test_the_windows_lock_pins_one_version_per_project():
    mod = load("build_app_windows.py")
    pins = mod.read_lock()
    assert pins, "scripts/windows-wheels.lock is missing"
    projects: dict[str, set[str]] = {}
    for spec in pins:
        name, _, version = spec.partition("==")
        projects.setdefault(name, set()).add(version)
    doubled = {k: v for k, v in projects.items() if len(v) > 1}
    assert not doubled, f"two versions of the same project in one bundle: {doubled}"
    for name in ("pywebview", "pythonnet", "tzdata", "psutil", "psycopg", "psycopg-binary"):
        assert name in projects, f"{name} is not pinned"
