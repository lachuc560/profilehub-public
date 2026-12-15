"""Docker primitives for the worker agent, with an explicit "unknown".

A stop proof may only say "no container" when Docker positively answered
that: `no such object`/`no such container` (any case). A daemon that cannot be reached,
a permission error or any other failure is UNKNOWN and blocks the proof
(REVIEW_V4_FOLLOWUP §3, V4-01/V4-02). Kill and remove report their outcome.
"""

from __future__ import annotations

import enum
import os
import subprocess
from dataclasses import dataclass

MANAGED_LABEL = "ph.managed"
ABSENT_MARKERS = ("no such object", "no such container")  # matched case-insensitively (Docker 29 lowercases)


def _absent(stderr: str) -> bool:
    low = stderr.lower()
    return any(m in low for m in ABSENT_MARKERS)


class ContainerState(enum.Enum):
    RUNNING = "running"  # running, paused, restarting or being removed: alive as far as a proof goes
    STOPPED = "stopped"  # exists, not running (created / exited / dead)
    ABSENT = "absent"  # Docker says it does not exist
    UNKNOWN = "unknown"  # Docker did not answer clearly


@dataclass
class DockerOps:
    """`env` lets a test point the CLI at a daemon that does not answer."""

    env: dict[str, str] | None = None
    timeout_s: float = 60.0

    def _run(self, args: list[str]) -> subprocess.CompletedProcess | None:
        try:
            return subprocess.run(["docker", *args], capture_output=True, text=True, timeout=self.timeout_s,
                                  env={**os.environ, **self.env} if self.env else None)
        except (OSError, subprocess.TimeoutExpired):
            return None

    def inspect(self, name: str) -> ContainerState:
        out = self._run(["inspect", "-f", "{{.State.Status}}", name])
        if out is None:
            return ContainerState.UNKNOWN
        if out.returncode != 0:
            return ContainerState.ABSENT if _absent(out.stderr) else ContainerState.UNKNOWN
        status = out.stdout.strip()
        if status in ("running", "paused", "restarting", "removing"):
            return ContainerState.RUNNING
        if status in ("created", "exited", "dead"):
            return ContainerState.STOPPED
        return ContainerState.UNKNOWN

    def kill(self, name: str) -> str:
        out = self._run(["kill", "--signal", "KILL", name])
        if out is None:
            return "error"
        if out.returncode == 0:
            return "killed"
        if _absent(out.stderr):
            return "absent"
        if "is not running" in out.stderr.lower():
            return "not_running"
        return "error"

    def remove(self, name: str) -> str:
        """Kill (if needed) and delete the container; its volume stays."""
        out = self._run(["rm", "-f", name])
        if out is None:
            return "error"
        if out.returncode == 0:
            return "removed"
        return "absent" if _absent(out.stderr) else "error"

    def list_managed(self, worker_id: str) -> list[tuple[str, str]]:
        """(container name, runtime id) of every container this worker owns, in
        any state. Raises when Docker does not answer: no reconcile on guesses."""
        out = self._run(["ps", "-a", "--filter", f"label={MANAGED_LABEL}=1", "--filter", f"label=ph.worker={worker_id}",
                         "--format", '{{.Names}}\t{{.Label "ph.runtime_id"}}'])
        if out is None or out.returncode != 0:
            raise RuntimeError(f"docker ps failed: {(out.stderr if out else 'no answer')[-300:]}")
        rows = []
        for line in out.stdout.splitlines():
            name, _, rid = line.partition("\t")
            if name:
                rows.append((name.strip(), rid.strip()))
        return rows
