"""Clocks shared by the agent and the runners it launches.

Grants carry an ABSOLUTE deadline on the worker's CLOCK_BOOTTIME plus the
worker's boot id, never a relative TTL: time a grant spends in a queue, a
docker start or a slow exec cannot extend it (REVIEW_V4_FOLLOWUP, V4-01).

On a Linux worker the agent and every container share the kernel, so the
mapping is the identity. On a DEV Mac the agent runs on the host and the
containers in Docker's VM; `ClockMap` then measures the VM clock and keeps
the LOWER bound of the offset, so a mapped deadline is never later than the
agent's own deadline in real time.
"""

from __future__ import annotations

import subprocess
import time
from collections.abc import Callable

from ..runtime.grant import SUSPEND_CLOCK, kernel_boot_id

CLOCK = SUSPEND_CLOCK


def now_s() -> float:
    """The agent's own deadline clock: the runner's (runtime/grant.py), which
    counts through suspend (CLOCK_BOOTTIME; CLOCK_MONOTONIC on macOS)."""
    return time.clock_gettime(CLOCK) if CLOCK is not None else time.monotonic()


def follow_docker_vm() -> None:
    """DEV Mac with runners in Docker's VM: the VM's clock stops while the Mac
    sleeps, so the agent uses a clock that stops too (time.monotonic there);
    ClockMap's offset would otherwise drift late after a sleep."""
    global CLOCK
    CLOCK = None


_BOOT_ID: str | None = None


def local_worker_clock() -> tuple[float, str]:
    """The runners share this machine's kernel: a Linux worker, or a desktop
    agent (ADR-006) whose runners are its own child processes."""
    global _BOOT_ID
    if _BOOT_ID is None:
        _BOOT_ID = kernel_boot_id()
        if _BOOT_ID == "no-boot-id":
            raise RuntimeError("this machine has no boot id the runner can check grants against")
    return now_s(), _BOOT_ID


def docker_vm_clock(container: str) -> Callable[[], tuple[float, str]]:
    """Read CLOCK_BOOTTIME (/proc/uptime, 10 ms resolution, truncated, so it
    only errs low) and the boot id of Docker's VM through a helper container."""

    def read() -> tuple[float, str]:
        out = subprocess.run(["docker", "exec", container, "cat", "/proc/uptime", "/proc/sys/kernel/random/boot_id"],
                             capture_output=True, text=True, timeout=10, check=True)
        lines = out.stdout.split("\n")
        return float(lines[0].split()[0]), lines[1].strip()

    return read


class ClockMap:
    def __init__(self, read_worker: Callable[[], tuple[float, str]], samples: int = 7) -> None:
        self.read_worker, self.samples = read_worker, samples
        self.offset = 0.0
        self.rtt = 0.0
        self.boot_id = ""
        self.calibrate()

    def calibrate(self) -> None:
        best: tuple[float, float, str] | None = None
        for _ in range(self.samples):
            t0 = now_s()
            worker, boot = self.read_worker()
            t1 = now_s()
            # The worker read happened at some agent time in [t0, t1]; using t1
            # gives offset <= true offset, i.e. mapped deadlines err early.
            cand = (t1 - t0, worker - t1, boot)
            if best is None or cand[0] < best[0]:
                best = cand
        assert best is not None
        self.rtt, self.offset, self.boot_id = best

    def to_worker(self, agent_t: float) -> float:
        return agent_t + self.offset

    def worker_now(self) -> float:
        return self.to_worker(now_s())
