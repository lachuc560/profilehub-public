"""Provisioning must survive a broken machine (review 20/11, item 4).

Every failure here was possible before: two profiles opening at once unpacked over each
other, a truncated zip raised BadZipFile out of a launch, the macOS app lost its exec bit
(`extractall` does not restore it), and the "already installed" shortcut trusted a file
that could be half an install.
"""
from __future__ import annotations

import hashlib
import os
import sys
import threading
import zipfile
from pathlib import Path

import pytest

from profilehub.engines import provision


def _zip(path: Path, entries: dict[str, bytes], *, execbit: str | None = None) -> str:
    with zipfile.ZipFile(path, "w") as z:
        for name, data in entries.items():
            info = zipfile.ZipInfo(name)
            if execbit and name == execbit:
                info.external_attr = 0o100755 << 16
            z.writestr(info, data)
    return hashlib.sha256(path.read_bytes()).hexdigest()


@pytest.fixture
def engine_env(tmp_path, monkeypatch):
    name = provision.ARCHIVES["amd64"]
    archive = tmp_path / name
    digest = _zip(archive, {"ShardX-Windows/chrome.exe": b"exe", "ShardX-Windows/locales/en-US.pak": b"en"})
    monkeypatch.setenv("PROFILEHUB_ENGINE_DIR", str(tmp_path / "engine"))
    monkeypatch.setenv("SHARDX_ARCHIVE_DIR", str(tmp_path))
    monkeypatch.delenv("PROFILEHUB_ENGINE_SLIM", raising=False)
    monkeypatch.setattr(provision, "expected_sha256", lambda arch=None: digest)
    monkeypatch.setattr(provision, "UNPACKED", {"amd64": "ShardX-Windows/chrome.exe"})
    monkeypatch.setattr(provision, "VERSION_BY_ARCH", {"amd64": "158.0.0.0", "arm64": "157.0.0.0"})
    monkeypatch.setattr(provision, "host_arch", lambda: "amd64")
    return tmp_path


def test_a_truncated_archive_is_a_provision_error_not_a_traceback(tmp_path, monkeypatch):
    name = provision.ARCHIVES["amd64"]
    (tmp_path / name).write_bytes(b"PK\x03\x04 not really a zip")
    monkeypatch.setenv("PROFILEHUB_ENGINE_DIR", str(tmp_path / "engine"))
    monkeypatch.setenv("SHARDX_ARCHIVE_DIR", str(tmp_path))
    # the pinned digest has to match the corrupt file so unpacking is what fails
    digest = hashlib.sha256((tmp_path / name).read_bytes()).hexdigest()
    monkeypatch.setattr(provision, "expected_sha256", lambda arch=None: digest)
    monkeypatch.setattr(provision, "UNPACKED", {"amd64": "ShardX-Windows/chrome.exe"})
    monkeypatch.setattr(provision, "VERSION_BY_ARCH", {"amd64": "158.0.0.0", "arm64": "157.0.0.0"})

    with pytest.raises(provision.EngineProvisionError) as exc:
        provision.ensure_engine("amd64")
    assert "zip" in str(exc.value).lower() or "archive" in str(exc.value).lower()
    assert not (tmp_path / "engine" / "158.0.0.0").exists()


def test_the_executable_bit_survives_unpacking(tmp_path, monkeypatch):
    """The macOS app is a Mach-O binary inside the archive: without +x it cannot start."""
    monkeypatch.setattr(provision, "UNPACKED", {"arm64": "ShardX.app/Contents/MacOS/ShardX"})
    monkeypatch.setattr(provision, "VERSION_BY_ARCH", {"amd64": "158.0.0.0", "arm64": "157.0.0.0"})
    monkeypatch.setattr(provision, "ARCHIVES", {"arm64": "ShardX-Mac-arm64.zip"})
    archive = tmp_path / "ShardX-Mac-arm64.zip"
    digest = _zip(archive, {"ShardX.app/Contents/MacOS/ShardX": b"#!bin"}, execbit="ShardX.app/Contents/MacOS/ShardX")
    monkeypatch.setenv("PROFILEHUB_ENGINE_DIR", str(tmp_path / "engine"))
    monkeypatch.setenv("SHARDX_ARCHIVE_DIR", str(tmp_path))
    monkeypatch.setenv("PROFILEHUB_ENGINE_SLIM", "0")
    monkeypatch.setattr(provision, "expected_sha256", lambda arch=None: digest)

    exe = provision.ensure_engine("arm64")

    assert exe.is_file()
    assert os.access(exe, os.X_OK), "the engine binary must be executable after unpacking"


def test_two_profiles_opening_at_once_unpack_once(engine_env, monkeypatch):
    calls: list[str] = []
    real = provision._fetch_archive

    def counting(archive: Path, name: str, arch: str) -> None:
        calls.append(name)
        real(archive, name, arch)

    monkeypatch.setattr(provision, "_fetch_archive", counting)
    results: list[Path] = []
    errors: list[BaseException] = []
    start = threading.Barrier(2)

    def run() -> None:
        start.wait()
        try:
            results.append(provision.ensure_engine("amd64"))
        except BaseException as exc:  # noqa: BLE001
            errors.append(exc)

    threads = [threading.Thread(target=run) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(20)

    assert not errors, errors
    assert len({str(p) for p in results}) == 1
    assert len(calls) == 1, f"the archive was fetched {len(calls)} times"


def test_the_fast_path_requires_a_marker_that_matches_the_pin(engine_env, monkeypatch):
    calls: list[str] = []
    monkeypatch.setattr(provision, "_fetch_archive",
                        lambda archive, name, arch: (calls.append(name),
                                                     Path(archive).write_bytes(
                                                         (engine_env / name).read_bytes())))
    exe = provision.ensure_engine("amd64")
    marker = exe.parent.parent / "engine.json"
    assert marker.is_file()
    calls.clear()

    assert provision.ensure_engine("amd64") == exe and calls == []      # marker ok: no fetch
    marker.write_text('{"archive_sha256": "%s"}' % ("0" * 64))          # wrong pin
    provision.ensure_engine("amd64")
    assert calls, "a marker that does not match the pinned digest must force a reinstall"
    marker.unlink()
    calls.clear()
    provision.ensure_engine("amd64")
    assert calls, "an engine without its marker is not trusted"


def test_interrupted_installs_do_not_poison_the_next_one(engine_env):
    exe = provision.ensure_engine("amd64")
    root = exe.parent.parent
    leftovers = root.parent / f"{root.name}.partial"
    leftovers.mkdir(parents=True)
    (leftovers / "junk").write_bytes(b"half an install")
    assert provision.ensure_engine("amd64").is_file()


@pytest.mark.parametrize("platform,machine,maxsize", [
    ("darwin", "x86_64", 2**63),   # Intel Mac: ShardX ships arm64 only for macOS
    ("linux", "x86_64", 2**63),    # Linux worker: no desktop engine at all
])
def test_host_arch_refuses_platforms_with_no_build(monkeypatch, platform, machine, maxsize):
    monkeypatch.setattr(sys, "platform", platform)
    monkeypatch.setattr(sys, "maxsize", maxsize)
    if platform == "darwin":
        monkeypatch.setattr(os, "uname", lambda: type("U", (), {"machine": machine})())
    with pytest.raises(provision.EngineProvisionError):
        provision.host_arch()
