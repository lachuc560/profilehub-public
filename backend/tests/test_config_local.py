"""Settings must read what the local install writes (review 20/11, item 2).

`local_mode.ensure()` exports PROFILEHUB_LOCAL_OBJECTS; if `load_settings` ignores it the
local install has no object store at all, every r0 commit fails and no profile ever
reaches Ready — which is what the Windows build did before this test existed.
"""
from __future__ import annotations

from pathlib import Path

from profilehub.config import ConfigError, load_settings
from profilehub.coordinator.store import LocalObjectStore


def test_the_local_object_store_from_the_environment_is_used(tmp_path, monkeypatch):
    monkeypatch.setenv("PROFILEHUB_DATABASE_URL", "postgresql://u@127.0.0.1:1/db")
    monkeypatch.setenv("PROFILEHUB_MASTER_KEY_FILE", str(tmp_path / "master.key"))
    monkeypatch.setenv("PROFILEHUB_LOCAL_OBJECTS", str(tmp_path / "objects"))
    monkeypatch.setenv("PROFILEHUB_ENV_FILE", str(tmp_path / "missing.env"))

    settings = load_settings()

    assert settings.local_objects == tmp_path / "objects"
    store = settings.object_store()
    assert isinstance(store, LocalObjectStore)
    assert store.root == tmp_path / "objects"


def test_no_store_configured_is_a_loud_error_not_a_silent_one(tmp_path, monkeypatch):
    monkeypatch.setenv("PROFILEHUB_DATABASE_URL", "postgresql://u@127.0.0.1:1/db")
    monkeypatch.setenv("PROFILEHUB_ENV_FILE", str(tmp_path / "missing.env"))
    for name in ("PROFILEHUB_LOCAL_OBJECTS", "PROFILEHUB_S3_BUCKET"):
        monkeypatch.delenv(name, raising=False)

    settings = load_settings()

    try:
        settings.object_store()
    except ConfigError as exc:
        assert "PROFILEHUB_LOCAL_OBJECTS" in str(exc)
    else:  # pragma: no cover - the failure mode we are protecting against
        raise AssertionError("a settings object with no store must refuse to build one")
