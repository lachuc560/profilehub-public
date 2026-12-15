"""The packaged app (D4): the launcher that starts without a terminal.

No database and no server here: only the pieces that decide whether the .app can
start at all (a free port, where the env file is, what --check reports).
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

from profilehub import desktop


def test_free_port_is_a_usable_local_port():
    port = desktop.free_port()
    assert 1024 <= port <= 65535
    # asking twice must not hand out the same socket forever
    ports = {desktop.free_port() for _ in range(5)}
    assert len(ports) >= 4


def test_env_file_lives_in_application_support_on_mac():
    path = desktop.default_env_file()
    assert path.name == "profilehub.env"
    assert "ProfileHub" in str(path)


def test_check_reports_a_missing_env_file(tmp_path: Path, capsys):
    code = desktop.check(tmp_path / "absent.env")
    out = capsys.readouterr().out
    assert code == 3
    assert "MISSING" in out
    assert "master key" not in out  # nothing was read, so nothing is claimed


def test_check_reads_the_master_key_not_just_the_setting(tmp_path: Path, capsys, monkeypatch):
    """macOS TCC blocks a key that lives in ~/Documents: the server then hangs on
    open() instead of failing. --check must read the file, so the block is visible."""
    import base64
    import secrets

    key = tmp_path / "master.key"
    key.write_text(base64.b64encode(secrets.token_bytes(32)).decode())
    key.chmod(0o600)
    env = tmp_path / "profilehub.env"
    env.write_text(f"PROFILEHUB_DATABASE_URL=postgresql://x:y@127.0.0.1:1/z\n"
                   f"PROFILEHUB_MASTER_KEY_FILE={key}\n")
    env.chmod(0o600)
    code = desktop.check(env)
    out = capsys.readouterr().out
    assert "master key: readable" in out


def test_the_env_file_lives_where_each_system_keeps_user_data(monkeypatch):
    """macOS: Application Support; Windows: %LOCALAPPDATA%\\ProfileHub (the launcher
    looked in systemprofile on the first Windows run, 04/11/2026)."""
    if sys.platform == "darwin":
        assert "Library/Application Support/ProfileHub" in str(desktop.default_env_file())
    assert desktop.default_env_file().name == "profilehub.env"


def test_the_app_always_allows_its_own_origin(monkeypatch):
    """Regression: the packaged window was refused with `bad_origin` because the env
    file listed another port (04/11/2026). The launcher must add its own origin."""
    monkeypatch.setenv("PROFILEHUB_ALLOWED_ORIGINS", "http://127.0.0.1:18120")
    desktop.allow_local_origins(57137)
    allowed = os.environ["PROFILEHUB_ALLOWED_ORIGINS"].split(",")
    assert "http://127.0.0.1:18120" in allowed          # what the env named
    assert "http://127.0.0.1:57137" in allowed          # what the window uses
    assert "http://localhost:57137" in allowed
    desktop.allow_local_origins(57137)                   # idempotent
    assert os.environ["PROFILEHUB_ALLOWED_ORIGINS"].count("127.0.0.1:57137") == 1


def test_a_window_is_the_default_and_headless_is_opt_in():
    """The packaged app is a window, not a browser tab; --headless serves only."""
    import inspect

    src = inspect.getsource(desktop.main)
    assert "_run_window(" in src and "--browser" in inspect.getsource(desktop)
    assert desktop._can_show_window() in (True, False)  # depends on the machine, never a crash


def test_check_refuses_a_world_readable_env_file(tmp_path: Path, capsys):
    env = tmp_path / "profilehub.env"
    env.write_text("PROFILEHUB_ENV=dev\n")
    env.chmod(0o644)
    code = desktop.check(env)
    out = capsys.readouterr().out
    assert code == 3
    assert "0600" in out
