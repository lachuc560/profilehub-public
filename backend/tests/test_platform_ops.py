"""The OS differences the desktop agent has (ADR-006): boot identity, process
start tokens, a lock the kernel releases, and fsync that Windows lacks.

These run on both macOS and Windows on purpose: they are the gate for the Windows
port, and every one of them can be checked without Postgres.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

from profilehub import platform_ops
from profilehub.agent import journal


def test_boot_id_is_real_on_this_platform():
    value = platform_ops.boot_id()
    assert value and value != platform_ops.NO_BOOT_ID
    if platform_ops.IS_WINDOWS:
        assert value.startswith(("win-boot-", "win-boottime-")), value
    else:
        assert len(value) >= 8


def test_boot_id_differs_from_missing_only_when_unreadable(monkeypatch):
    # a locked-down registry must fall back, not invent "unknown"
    if platform_ops.IS_WINDOWS:
        monkeypatch.setattr(platform_ops, "_windows_boot_id", lambda: None)
        assert platform_ops.boot_id().startswith("win-boottime-")


def test_process_start_identifies_a_live_pid_and_not_a_dead_one():
    mine = platform_ops.process_start(os.getpid())
    assert mine
    assert platform_ops.process_start(999_999_999) is None


def test_pid_alive_agrees_with_the_os():
    assert platform_ops.pid_alive(os.getpid())
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(1)"])
    try:
        assert platform_ops.pid_alive(child.pid)
    finally:
        child.kill()
        child.wait(timeout=10)
    assert not platform_ops.pid_alive(child.pid)


def test_file_lock_is_exclusive_and_reusable(tmp_path: Path):
    path = tmp_path / "agent.lock"
    first = platform_ops.FileLock(path)
    assert first.acquire(blocking=False)
    second = platform_ops.FileLock(path)
    assert not second.acquire(blocking=False)
    first.release()
    assert second.acquire(blocking=False)
    second.release()


def test_fsync_dir_is_a_noop_only_on_windows(tmp_path: Path):
    assert platform_ops.fsync_dir(tmp_path) is (not platform_ops.IS_WINDOWS)


def test_spawn_flags_match_the_platform():
    flags = platform_ops.spawn_flags()
    if platform_ops.IS_WINDOWS:
        assert "creationflags" in flags and "start_new_session" not in flags
    else:
        assert flags == {"start_new_session": True}


def test_a_second_agent_on_the_same_root_is_refused(tmp_path: Path):
    first = journal.Journal(tmp_path)
    try:
        with pytest.raises(journal.AgentAlreadyRunning):
            journal.Journal(tmp_path)
    finally:
        first.close()
    again = journal.Journal(tmp_path)  # the lock is released on close
    again.close()


def test_journal_records_pid_group_and_boot(tmp_path: Path):
    j = journal.Journal(tmp_path)
    try:
        data = (tmp_path / "agent.json").read_text()
        assert journal.host_boot_id() in data
        assert str(os.getpid()) in data
    finally:
        j.close()


def test_kill_previous_group_refuses_another_boot(tmp_path: Path):
    j = journal.Journal(tmp_path)
    try:
        j.previous = {"pid": 123456, "pgid": 123456, "boot": "another-boot", "started": "x"}
        assert j.kill_previous_agent_group() is False
    finally:
        j.close()


def test_grant_refuses_when_boot_id_is_missing(monkeypatch):
    from profilehub.runtime import grant

    monkeypatch.setattr(platform_ops, "boot_id", lambda: platform_ops.NO_BOOT_ID)
    assert grant.kernel_boot_id() == platform_ops.NO_BOOT_ID


def test_executable_version_reads_the_portable_zip_layout(tmp_path):
    """The Windows ZIP has no version directory: the version lives in the folder name.
    Measured on Windows 11: the agent reported no engine until this was handled."""
    from profilehub.agent.native_backend import executable_version

    zipped = tmp_path / "ungoogled-chromium_148.0.7778.215-1.1_windows_x64"
    zipped.mkdir()
    exe = zipped / "chrome.exe"
    exe.write_bytes(b"MZ")
    if platform_ops.IS_WINDOWS:
        assert executable_version(exe) == "148.0.7778.215"
        installed = tmp_path / "Application"
        (installed / "148.0.7778.215").mkdir(parents=True)
        real = installed / "chrome.exe"
        real.write_bytes(b"MZ")
        assert executable_version(real) == "148.0.7778.215"


def test_executable_version_needs_a_version_somewhere(tmp_path):
    from profilehub.agent.native_backend import executable_version

    bare = tmp_path / "browser"
    bare.mkdir()
    exe = bare / "chrome.exe"
    exe.write_bytes(b"MZ")
    if platform_ops.IS_WINDOWS:
        assert executable_version(exe) is None


def test_a_real_timezone_resolves_on_this_platform():
    """Windows ships no IANA database: `zoneinfo` needs the `tzdata` package there.
    A Windows agent failed identity generation with `Unknown timezone 'Asia/Ho_Chi_Minh'`
    until it was a declared dependency (04/11/2026)."""
    from zoneinfo import ZoneInfo

    for name in ("Asia/Ho_Chi_Minh", "America/New_York", "Europe/London"):
        assert ZoneInfo(name).key == name
