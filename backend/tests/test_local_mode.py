"""The one-PC install (review 20/11, item 3): key once, scram, and a real stop.

These tests never start PostgreSQL; they cover the decisions that were wrong: creating a
new master key next to an existing database (every snapshot becomes unreadable), and
`initdb -A trust` giving any local process superuser access.
"""
from __future__ import annotations

import base64
import json
import os
import stat
from pathlib import Path

import pytest

from profilehub import local_mode


def test_a_key_is_created_once_and_never_replaced(tmp_path):
    key = tmp_path / "master.key"
    local_mode._ensure_key(key, pgdata=tmp_path / "pgdata")
    first = key.read_bytes()
    assert len(base64.b64decode(first)) == 32
    if os.name != "nt":
        assert stat.S_IMODE(key.stat().st_mode) == 0o600
    local_mode._ensure_key(key, pgdata=tmp_path / "pgdata")  # idempotent
    assert key.read_bytes() == first


def test_a_database_without_its_key_is_a_stop_not_a_new_key(tmp_path):
    """Losing the key means every stored snapshot is unreadable; starting over silently
    would look like data loss the next time the person opens a profile."""
    pgdata = tmp_path / "pgdata"
    pgdata.mkdir()
    (pgdata / "PG_VERSION").write_text("16\n")
    key = tmp_path / "master.key"

    with pytest.raises(RuntimeError) as exc:
        local_mode._ensure_key(key, pgdata=pgdata)

    assert "master key" in str(exc.value) and not key.exists()


def test_two_starts_at_the_same_time_agree_on_one_key(tmp_path, monkeypatch):
    import threading

    key = tmp_path / "master.key"
    seen: list[bytes] = []
    start = threading.Barrier(2)

    def run() -> None:
        start.wait()
        local_mode._ensure_key(key, pgdata=tmp_path / "pgdata")
        seen.append(key.read_bytes())

    threads = [threading.Thread(target=run) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(10)
    assert len(seen) == 2 and seen[0] == seen[1]


def test_a_missing_postgres_is_reported_not_ignored(tmp_path, monkeypatch):
    monkeypatch.setattr(local_mode, "root_dir", lambda: tmp_path)
    monkeypatch.setattr(local_mode, "_bundle_pg_bin", lambda: None)
    with pytest.raises(RuntimeError) as exc:
        local_mode.ensure()
    assert "PostgreSQL" in str(exc.value)


def test_initdb_uses_scram_with_a_password_file(tmp_path, monkeypatch):
    calls: list[list[str]] = []
    seen_pwfile: list[str] = []

    def fake_run(cmd, **kw):
        calls.append(cmd)
        if "--pwfile" in cmd:  # read it while initdb would: the file is deleted afterwards
            seen_pwfile.append(Path(cmd[cmd.index("--pwfile") + 1]).read_text().strip())
        return type("R", (), {"returncode": 0, "stdout": "", "stderr": ""})()

    monkeypatch.setattr(local_mode, "_run", fake_run)
    monkeypatch.setattr(local_mode, "_port_open", lambda port: True)
    monkeypatch.setattr(local_mode, "_free_port", lambda: 55432)
    bin_dir = tmp_path / "pgsql" / "bin"
    bin_dir.mkdir(parents=True)

    local_mode._ensure_pg(tmp_path, bin_dir, password="s3cret-pw")

    initdb = next(c for c in calls if c[0].endswith(("initdb", "initdb.exe")))
    assert "-A" in initdb and initdb[initdb.index("-A") + 1] == "scram-sha-256"
    assert "--pwfile" in initdb and "trust" not in initdb
    assert seen_pwfile == ["s3cret-pw"]
    # The password must survive: it is what the app uses on the next start.
    stored = json.loads((tmp_path / "local.json").read_text())
    assert stored["pg_password"] == "s3cret-pw"


def test_an_existing_trust_database_is_moved_to_scram(tmp_path, monkeypatch):
    pgdata = tmp_path / "pgdata"
    pgdata.mkdir()
    (pgdata / "PG_VERSION").write_text("16\n")
    (pgdata / "pg_hba.conf").write_text(
        "local   all all trust\nhost    all all 127.0.0.1/32 trust\nhost    all all ::1/128 trust\n")
    bin_dir = tmp_path / "pgsql" / "bin"
    bin_dir.mkdir(parents=True)
    ran: list[list[str]] = []
    monkeypatch.setattr(local_mode, "_run", lambda cmd, **kw: ran.append(cmd) or type(
        "R", (), {"returncode": 0, "stdout": "", "stderr": ""})())

    local_mode._upgrade_hba(pgdata, bin_dir, port=55432, password="pw")

    hba = (pgdata / "pg_hba.conf").read_text()
    assert "scram-sha-256" in hba and "trust" not in hba
    assert any("ALTER ROLE" in " ".join(c) for c in ran)


def test_stop_is_a_no_op_when_nothing_was_ever_started(tmp_path, monkeypatch):
    monkeypatch.setattr(local_mode, "root_dir", lambda: tmp_path)
    local_mode.stop()  # no local.json: must not raise, must not shell out


def test_stop_asks_pg_ctl_for_a_fast_shutdown(tmp_path, monkeypatch):
    (tmp_path / "local.json").write_text(json.dumps({"pg_port": 55432}))
    (tmp_path / "pgdata").mkdir()
    (tmp_path / "pgdata" / "PG_VERSION").write_text("16\n")
    bin_dir = tmp_path / "pgsql" / "bin"
    bin_dir.mkdir(parents=True)
    calls: list[list[str]] = []
    monkeypatch.setattr(local_mode, "root_dir", lambda: tmp_path)
    monkeypatch.setattr(local_mode, "_bundle_pg_bin", lambda: bin_dir)
    monkeypatch.setattr(local_mode, "_run", lambda cmd, **kw: calls.append(cmd) or type(
        "R", (), {"returncode": 0, "stdout": "", "stderr": ""})())

    local_mode.stop()

    argv = calls[0]
    assert argv[argv.index("stop"):] == ["stop", "-m", "fast", "-w", "-t", "30"]


def test_a_failed_password_change_does_not_leave_a_trust_rule(tmp_path, monkeypatch):
    """The first Windows attempt raised mid-repair and left loopback trust behind."""
    pgdata = tmp_path / "pgdata"
    pgdata.mkdir()
    (pgdata / "PG_VERSION").write_text("16\n")
    (pgdata / "pg_hba.conf").write_text("host all all 127.0.0.1/32 scram-sha-256\n")
    bin_dir = tmp_path / "pgsql" / "bin"
    bin_dir.mkdir(parents=True)

    def fake_run(cmd, **kw):
        joined = " ".join(cmd)
        if "ALTER ROLE" in joined:
            return type("R", (), {"returncode": 1, "stdout": "", "stderr": "unrecognized role option"})()
        if "-tAc" in joined and "SELECT 1" in joined:
            # first probes fail (no password yet), the final one succeeds
            return type("R", (), {"returncode": 0 if kw.get("env") else 1, "stdout": "1" if kw.get("env") else "",
                                  "stderr": ""})()
        return type("R", (), {"returncode": 0, "stdout": "", "stderr": ""})()

    monkeypatch.setattr(local_mode, "_run", fake_run)
    with pytest.raises(RuntimeError):
        local_mode._upgrade_hba(pgdata, bin_dir, port=55432, password="pw")

    hba = (pgdata / "pg_hba.conf").read_text()
    assert not [line for line in hba.splitlines() if line.startswith("host") and line.endswith("trust")], hba


def test_a_leftover_trust_rule_is_removed_once_login_works(tmp_path, monkeypatch):
    pgdata = tmp_path / "pgdata"
    pgdata.mkdir()
    (pgdata / "pg_hba.conf").write_text(
        "host all all 127.0.0.1/32 trust\nhost all all 127.0.0.1/32 scram-sha-256\n")
    bin_dir = tmp_path / "pgsql" / "bin"
    bin_dir.mkdir(parents=True)
    monkeypatch.setattr(local_mode, "_run", lambda cmd, **kw: type("R", (), {"returncode": 0, "stdout": "",
                                                                             "stderr": ""})())
    local_mode._strip_loopback_trust(pgdata, bin_dir, 55432)
    hba = (pgdata / "pg_hba.conf").read_text()
    assert "trust" not in hba and "scram-sha-256" in hba
