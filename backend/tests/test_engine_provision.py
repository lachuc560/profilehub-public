"""Engine provisioning: only a verified archive is unpacked, and a bad one never is."""
from __future__ import annotations

import hashlib
import zipfile
from pathlib import Path

import pytest

from profilehub.engines import provision


def _archive(path: Path, payload: bytes) -> str:
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("ShardX-Windows/chrome.exe", payload)
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_a_pinned_archive_installs_and_is_reused(tmp_path, monkeypatch):
    archive = tmp_path / "ShardX-Windows.zip"
    digest = _archive(archive, b"fake-chrome")
    monkeypatch.setenv("PROFILEHUB_ENGINE_DIR", str(tmp_path / "engine"))
    monkeypatch.setenv("SHARDX_ARCHIVE_DIR", str(tmp_path))
    monkeypatch.setattr(provision, "expected_sha256", lambda arch=None: digest)
    monkeypatch.setattr(provision, "UNPACKED", {"amd64": "ShardX-Windows/chrome.exe"})
    monkeypatch.setattr(provision, "VERSION_BY_ARCH", {"amd64": "158.0.0.0", "arm64": "157.0.0.0"})

    exe = provision.ensure_engine("amd64")
    assert exe.is_file() and exe.read_bytes() == b"fake-chrome"
    # A second call must not reinstall: the executable is already there.
    before = exe.stat().st_mtime_ns
    assert provision.ensure_engine("amd64") == exe
    assert exe.stat().st_mtime_ns == before


def test_a_corrupt_archive_is_refused_and_leaves_nothing_behind(tmp_path, monkeypatch):
    archive = tmp_path / "ShardX-Windows.zip"
    _archive(archive, b"tampered")
    monkeypatch.setenv("PROFILEHUB_ENGINE_DIR", str(tmp_path / "engine"))
    monkeypatch.setenv("SHARDX_ARCHIVE_DIR", str(tmp_path))
    monkeypatch.setattr(provision, "expected_sha256", lambda arch=None: "0" * 64)
    monkeypatch.setattr(provision, "UNPACKED", {"amd64": "ShardX-Windows/chrome.exe"})
    monkeypatch.setattr(provision, "VERSION_BY_ARCH", {"amd64": "158.0.0.0", "arm64": "157.0.0.0"})

    with pytest.raises(provision.EngineProvisionError) as e:
        provision.ensure_engine("amd64")
    assert "sha256 mismatch" in str(e.value)
    assert not (tmp_path / "engine" / "158.0.0.0").exists()


def test_autofetch_off_refuses_instead_of_downloading(tmp_path, monkeypatch):
    monkeypatch.setenv("PROFILEHUB_ENGINE_DIR", str(tmp_path / "engine"))
    monkeypatch.setenv("PROFILEHUB_ENGINE_AUTOFETCH", "0")
    monkeypatch.setattr(provision, "UNPACKED", {"amd64": "ShardX-Windows/chrome.exe"})
    monkeypatch.setattr(provision, "VERSION_BY_ARCH", {"amd64": "158.0.0.0", "arm64": "157.0.0.0"})
    with pytest.raises(provision.EngineProvisionError):
        provision.ensure_engine("amd64")


def test_the_install_drops_unused_locales_and_keeps_ours(tmp_path, monkeypatch):
    """43 MB of UI locales and the software rasteriser are never used by a profile."""
    import hashlib
    import zipfile

    archive = tmp_path / "ShardX-Windows.zip"
    files = {
        "ShardX-Windows/chrome.exe": b"exe",
        "ShardX-Windows/locales/en-US.pak": b"en",
        "ShardX-Windows/locales/vi.pak": b"vi",
        "ShardX-Windows/locales/zh-TW.pak": b"zh" * 1000,
        "ShardX-Windows/locales/de_FEMININE.pak": b"de" * 500,
        "ShardX-Windows/vk_swiftshader.dll": b"sw" * 2000,
    }
    with zipfile.ZipFile(archive, "w") as z:
        for name, data in files.items():
            z.writestr(name, data)
    digest = hashlib.sha256(archive.read_bytes()).hexdigest()
    monkeypatch.setenv("PROFILEHUB_ENGINE_DIR", str(tmp_path / "engine"))
    monkeypatch.setenv("SHARDX_ARCHIVE_DIR", str(tmp_path))
    monkeypatch.delenv("PROFILEHUB_ENGINE_SLIM", raising=False)
    monkeypatch.setattr(provision, "expected_sha256", lambda arch=None: digest)
    monkeypatch.setattr(provision, "UNPACKED", {"amd64": "ShardX-Windows/chrome.exe"})
    monkeypatch.setattr(provision, "VERSION_BY_ARCH", {"amd64": "158.0.0.0", "arm64": "157.0.0.0"})

    exe = provision.ensure_engine("amd64")
    root = exe.parent
    assert (root / "locales" / "en-US.pak").is_file() and (root / "locales" / "vi.pak").is_file()
    assert not (root / "locales" / "zh-TW.pak").exists()
    assert not (root / "locales" / "de_FEMININE.pak").exists()
    assert not (root / "vk_swiftshader.dll").exists()
