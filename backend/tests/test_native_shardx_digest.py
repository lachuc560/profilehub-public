"""The desktop agent offers ShardX only when the installed engine is the pinned archive."""
from __future__ import annotations

from pathlib import Path

import pytest

from profilehub.agent import native_backend as nb
from profilehub.engines import provision


def test_digest_reports_the_pinned_archive_and_propagates_to_the_runner(tmp_path, monkeypatch):
    engine = tmp_path / "ShardX-Windows" / "chrome.exe"
    engine.parent.mkdir(parents=True)
    engine.write_bytes(b"exe")
    monkeypatch.setattr(provision, "installed_verified", lambda arch=None: engine)
    monkeypatch.setattr(provision, "bundled_executable", lambda arch=None: None)
    monkeypatch.setattr(provision, "host_arch", lambda: "amd64")
    monkeypatch.setattr(provision, "expected_sha256", lambda arch=None: "a" * 64)
    monkeypatch.setattr(nb, "executable_version", lambda p: "148.0.7778.215")

    backend = object.__new__(nb.NativeRuntimeBackend)
    backend.cfg = type("Cfg", (), {"executables": {}, "deployment": "dev"})()
    digests = backend.image_digests()
    assert digests["shardx_chromium"] == f"native:158.0.8127.88:sha256:{'a' * 64}"

    env = backend._env(browser=True)
    assert env["SHARDX_EXECUTABLE"] == str(engine)


def test_no_digest_when_the_engine_is_not_verified(tmp_path, monkeypatch):
    monkeypatch.setattr(provision, "installed_verified", lambda arch=None: None)
    monkeypatch.setattr(provision, "bundled_executable", lambda arch=None: None)
    backend = object.__new__(nb.NativeRuntimeBackend)
    backend.cfg = type("Cfg", (), {"executables": {}, "deployment": "dev"})()
    assert "shardx_chromium" not in backend.image_digests()
    assert "SHARDX_EXECUTABLE" not in backend._env(browser=True)


def test_an_unsupported_host_reports_nothing_instead_of_raising(monkeypatch):
    monkeypatch.setattr(provision, "installed_verified", lambda arch=None: Path("/nope"))
    monkeypatch.setattr(provision, "bundled_executable", lambda arch=None: None)

    def boom(arch=None):
        raise provision.EngineProvisionError("no build for this platform")

    monkeypatch.setattr(provision, "host_arch", boom)
    backend = object.__new__(nb.NativeRuntimeBackend)
    backend.cfg = type("Cfg", (), {"executables": {}, "deployment": "dev"})()
    assert "shardx_chromium" not in backend.image_digests()


def test_identity_generation_passes_the_persona_and_allows_cross_os_for_shardx(monkeypatch):
    calls: list[tuple[str, ...]] = []

    class Done:
        returncode = 0
        stderr = ""
        stdout = '{"engine": "shardx_chromium", "payload": {}}'

    backend = object.__new__(nb.NativeRuntimeBackend)
    backend.cfg = type("Cfg", (), {"executables": {}, "deployment": "dev"})()
    backend.host_os = "macos"
    monkeypatch.setattr(backend, "_python", lambda *args, **kw: calls.append(args) or Done())

    request = {"target_os": "windows", "locale": "en-US", "timezone": "America/New_York",
               "persona": "win-uhd630", "seed": 7}
    backend.generate_identity("shardx_chromium", request)

    argv = calls[0]
    assert "--persona=win-uhd630" in argv and "--seed=7" in argv


def test_fingerprint_chromium_still_refuses_a_persona_from_another_os():
    backend = object.__new__(nb.NativeRuntimeBackend)
    backend.cfg = type("Cfg", (), {"executables": {}, "deployment": "dev"})()
    backend.host_os = "macos"
    request = {"target_os": "windows", "locale": "en-US", "timezone": "America/New_York", "seed": 7}
    with pytest.raises(nb.LaunchError):
        backend.generate_identity("fingerprint_chromium", request)
