"""Small hardening items from the 20/11 review (item 7)."""
from __future__ import annotations

import uuid

import pytest

from profilehub import db, local_mode
from profilehub.config import ConfigError, load_settings


def test_migrate_refuses_a_file_name_that_is_not_a_migration(tmp_path, monkeypatch):
    """Sixteen `0010_x 2.sql` copies once ran twice and broke a fresh schema."""
    with pytest.raises(RuntimeError) as exc:
        db.migration_name_ok("0010_identity_jobs 2.sql")
    assert "migration" in str(exc.value).lower() or "0010" in str(exc.value)


def test_migrate_refuses_a_duplicate_number():
    assert db.migration_name_ok("0010_identity_jobs.sql") == 10
    with pytest.raises(RuntimeError):
        db.migration_name_ok("10_identity_jobs.sql")  # not four digits


def test_production_refuses_to_start_without_allowed_origins(tmp_path, monkeypatch):
    monkeypatch.setenv("PROFILEHUB_DATABASE_URL", "postgresql://u@127.0.0.1:1/db")
    monkeypatch.setenv("PROFILEHUB_ENV", "production")
    monkeypatch.setenv("PROFILEHUB_ENV_FILE", str(tmp_path / "missing.env"))
    monkeypatch.delenv("PROFILEHUB_ALLOWED_ORIGINS", raising=False)
    monkeypatch.setenv("PROFILEHUB_S3_BUCKET", "b")
    with pytest.raises(ConfigError) as exc:
        load_settings()
    assert "PROFILEHUB_ALLOWED_ORIGINS" in str(exc.value)
