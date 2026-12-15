"""The agent's durable runtime registry.

One agent process per worker holds `agent.lock` (flock; the kernel drops it
when the process dies). Every runtime the agent accepts is written here, and
its create intent is fsynced BEFORE any container can exist. A restarted
agent therefore reconciles from this record plus Docker labels plus the
coordinator, never from an empty in-memory dict (REVIEW_V4_FOLLOWUP, V4-01).
"""

from __future__ import annotations

import json
import os
import uuid
from pathlib import Path
from typing import Any

from .. import platform_ops


class AgentAlreadyRunning(RuntimeError):
    pass


def host_boot_id() -> str:
    """This host's boot identity (Linux boot_id, macOS kern.bootsessionuuid,
    Windows BootId); the platform layer owns the differences."""
    return platform_ops.boot_id()


def process_start(pid: int) -> str | None:
    """A token that changes when a PID is reused: start time since boot."""
    return platform_ops.process_start(pid)


def pid_alive(pid: int) -> bool:
    return platform_ops.pid_alive(pid)


def group_alive(pgid: int) -> bool:
    return platform_ops.group_alive(pgid)


class Journal:
    def __init__(self, root: Path, instance: str | None = None) -> None:
        self.root = root
        root.mkdir(parents=True, exist_ok=True, mode=0o700)
        (root / "runtimes").mkdir(exist_ok=True, mode=0o700)
        self._lock = platform_ops.FileLock(root / "agent.lock")
        if not self._lock.acquire(blocking=False):
            raise AgentAlreadyRunning(f"another agent holds {root / 'agent.lock'}")
        self._lock_fd = self._lock._fd  # kept for the old attribute readers
        self.instance = instance or uuid.uuid4().hex
        me = root / "agent.json"
        self.previous: dict[str, Any] | None = json.loads(me.read_text()) if me.exists() else None
        self._write(me, {"instance": self.instance, "pid": os.getpid(), "pgid": platform_ops.own_group(),
                         "boot": host_boot_id(), "started": process_start(os.getpid())})

    @staticmethod
    def _write(path: Path, data: dict[str, Any]) -> None:
        tmp = path.with_name(f".{path.name}.tmp-{uuid.uuid4().hex[:6]}")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w") as f:
            json.dump(data, f, default=str)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
        platform_ops.fsync_dir(path.parent)

    def _path(self, runtime_id: Any) -> Path:
        return self.root / "runtimes" / f"{runtime_id}.json"

    def put(self, runtime_id: Any, entry: dict[str, Any]) -> None:
        self._write(self._path(runtime_id), entry)

    def update(self, runtime_id: Any, **changes: Any) -> None:
        entry = self.get(runtime_id) or {}
        self.put(runtime_id, {**entry, **changes})

    def get(self, runtime_id: Any) -> dict[str, Any] | None:
        p = self._path(runtime_id)
        return json.loads(p.read_text()) if p.exists() else None

    def ids(self) -> list[str]:
        return [p.stem for p in (self.root / "runtimes").glob("*.json")]

    def remove(self, runtime_id: Any) -> None:
        self._path(runtime_id).unlink(missing_ok=True)

    def kill_previous_agent_group(self) -> bool:
        """Docker CLI children of a killed agent may outlive it; end them first.

        Only the SAME process group: same host boot, and the group leader (the
        old agent) still has the start time recorded for it, or it is gone and
        the group id is not reused by anyone. After a reboot, or when the record
        cannot be verified, nothing is killed (V5 §6: never a reused PID)."""
        prev = self.previous or {}
        pgid, pid = prev.get("pgid"), prev.get("pid")
        if not pgid or pgid == platform_ops.own_group() or pid == os.getpid():
            return False
        if not prev.get("boot") or prev.get("boot") != host_boot_id() or not prev.get("started"):
            return False  # another boot, or an old record without identity: the group is not ours to kill
        if pid_alive(pid) and process_start(pid) != prev["started"]:
            return False  # the PID now belongs to a different process
        # Leader gone but the group alive: the kernel does not reuse a PID that is
        # still a process-group id, so the members are the old agent's children.
        if not group_alive(pgid):
            return False
        return platform_ops.kill_group(int(pgid))

    def close(self) -> None:
        """Release the lock (a crashed process releases it implicitly)."""
        self._lock.release()
        self._lock_fd = -1
