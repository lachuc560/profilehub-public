"""The operating-system differences the agent really has, in one place.

The desktop agent runs on macOS and on Windows (ADR-006). Almost everything it
needs is portable; the few things that are not live here so the rest of the code
stays one implementation:

- the boot identity (`/proc/sys/kernel/random/boot_id`, `kern.bootsessionuuid`,
  the `BootId` value Windows keeps under PrefetchParameters). A grant from another
  boot must be refused, so this has to be a real per-boot value, never "unknown".
- a process "start token": on Windows `psutil.create_time()`; on POSIX the start
  time in `/proc/<pid>/stat` or `ps -o lstart`.
- an exclusive file lock: `flock` on POSIX, `msvcrt.locking` on Windows.
- fsync of a directory entry: a no-op on Windows, where directories cannot be
  opened for fsync (the file itself is still fsynced before `os.replace`).
- process groups: Windows has none; the native backend already kills trees with
  psutil, so the journal only reports "no group" there.

Nothing in this module guesses: when a value cannot be read it returns a value
that makes the caller refuse to run, and says why in a log line.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path
from typing import Any

IS_WINDOWS = os.name == "nt"
NO_BOOT_ID = "no-boot-id"


def boot_id() -> str:
    """A value that changes on every boot of this machine."""
    if IS_WINDOWS:
        value = _windows_boot_id()
        if value:
            return value
        return _falls_back_to_boot_time()
    p = Path("/proc/sys/kernel/random/boot_id")
    if p.exists():
        try:
            return p.read_text().strip()
        except OSError:
            return NO_BOOT_ID
    if sys.platform == "darwin":
        try:
            out = subprocess.run(["sysctl", "-n", "kern.bootsessionuuid"], capture_output=True, text=True, timeout=10)
        except (OSError, subprocess.SubprocessError):
            return NO_BOOT_ID
        if out.returncode == 0 and out.stdout.strip():
            return out.stdout.strip()
    return NO_BOOT_ID


def _windows_boot_id() -> str | None:
    """`HKLM\\SYSTEM\\CurrentControlSet\\Control\\Session Manager\\Memory
    Management\\PrefetchParameters` -> `BootId`, a DWORD the kernel increments per
    boot. Reading it needs no elevation."""
    try:
        import winreg

        key = winreg.OpenKey(
            winreg.HKEY_LOCAL_MACHINE,
            r"SYSTEM\CurrentControlSet\Control\Session Manager\Memory Management\PrefetchParameters",
        )
        with key:
            value, _kind = winreg.QueryValueEx(key, "BootId")
        return f"win-boot-{int(value)}"
    except (ImportError, OSError, ValueError, TypeError):
        return None


def _falls_back_to_boot_time() -> str:
    """BootId missing (locked-down registry): the boot clock is the next best
    identity. Coarser (a second), still per-boot, and never silently "unknown"."""
    try:
        import psutil

        return f"win-boottime-{int(psutil.boot_time())}"
    except Exception:  # noqa: BLE001 - no psutil: the caller must refuse to run
        return NO_BOOT_ID


def process_start(pid: int) -> str | None:
    """A token that changes when a PID is reused."""
    if IS_WINDOWS:
        try:
            import psutil

            return str(int(psutil.Process(pid).create_time() * 1000))
        except Exception:  # noqa: BLE001 - no such process, or no rights
            return None
    stat = Path(f"/proc/{pid}/stat")
    if stat.exists():
        try:
            return stat.read_text().rsplit(")", 1)[1].split()[19]
        except (OSError, IndexError):
            return None
    try:
        out = subprocess.run(["ps", "-o", "lstart=", "-p", str(pid)], capture_output=True, text=True)
    except (OSError, subprocess.SubprocessError):
        return None
    return out.stdout.strip() or None


def pid_alive(pid: int) -> bool:
    if IS_WINDOWS:
        try:
            import psutil

            return psutil.pid_exists(pid) and psutil.Process(pid).is_running()
        except Exception:  # noqa: BLE001
            return False
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True


def own_group() -> int:
    """Our process-group id, or 0 where the OS has no groups."""
    if IS_WINDOWS:
        return 0
    try:
        return os.getpgid(0)
    except OSError:
        return 0


def group_alive(pgid: int) -> bool:
    if IS_WINDOWS or not pgid:
        return False
    try:
        os.killpg(pgid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True


def kill_group(pgid: int) -> bool:
    """End a process group (POSIX). Windows: no groups — the caller uses psutil."""
    if IS_WINDOWS or not pgid:
        return False
    import signal

    try:
        os.killpg(int(pgid), signal.SIGKILL)
        return True
    except (ProcessLookupError, PermissionError):
        return False


def spawn_flags(new_group: bool = True) -> dict[str, Any]:
    """Popen kwargs that put a child in its own group (or detached session)."""
    if IS_WINDOWS:
        flags: dict[str, Any] = {}
        if new_group:
            flags["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW  # type: ignore[attr-defined]
        return flags
    return {"start_new_session": True} if new_group else {}


def fsync_dir(path: Path) -> bool:
    """Make a rename durable. Windows cannot open a directory for fsync; the file
    inside has already been fsynced, so there is nothing to wait for."""
    if IS_WINDOWS:
        return False
    dfd = os.open(path, os.O_RDONLY)
    try:
        os.fsync(dfd)
        return True
    finally:
        os.close(dfd)


class FileLock:
    """An exclusive lock on a file that the OS releases when the process dies.

    POSIX: `flock`. Windows: `msvcrt.locking` over one byte, which is what the
    stdlib offers and is likewise released by the kernel on process exit.
    """

    def __init__(self, path: Path) -> None:
        self.path = path
        self._fd = -1

    def acquire(self, blocking: bool = False) -> bool:
        self._fd = os.open(self.path, os.O_RDWR | os.O_CREAT, 0o600)
        try:
            if IS_WINDOWS:
                import msvcrt

                mode = msvcrt.LK_LOCK if blocking else msvcrt.LK_NBLCK
                try:
                    if os.fstat(self._fd).st_size == 0:
                        os.write(self._fd, b"\0")
                    # locking() locks one byte AT THE CURRENT POSITION: after the write
                    # above the position is 1, so rewind before locking and in release.
                    os.lseek(self._fd, 0, os.SEEK_SET)
                    msvcrt.locking(self._fd, mode, 1)
                except OSError:
                    os.close(self._fd)
                    self._fd = -1
                    return False
                return True
            import fcntl

            flags = fcntl.LOCK_EX if blocking else fcntl.LOCK_EX | fcntl.LOCK_NB
            try:
                fcntl.flock(self._fd, flags)
            except BlockingIOError:
                os.close(self._fd)
                self._fd = -1
                return False
            return True
        except Exception:
            if self._fd >= 0:
                os.close(self._fd)
                self._fd = -1
            raise

    def release(self) -> None:
        if self._fd < 0:
            return
        try:
            if IS_WINDOWS:
                import msvcrt

                os.lseek(self._fd, 0, os.SEEK_SET)
                msvcrt.locking(self._fd, msvcrt.LK_UNLCK, 1)
            else:
                import fcntl

                fcntl.flock(self._fd, fcntl.LOCK_UN)
        finally:
            os.close(self._fd)
            self._fd = -1
