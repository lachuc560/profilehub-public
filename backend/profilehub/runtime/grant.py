"""The deadman grant a runner holds (REVIEW_V4_FOLLOWUP, V4-01).

A grant is `{sequence, deadline, boot_id, runtime_id, max_valid_s}` where
`deadline` is ABSOLUTE on this kernel's CLOCK_BOOTTIME. The runner never turns
a relative TTL into a deadline on arrival, so time a grant spent queued or in
transit cannot extend it. It is bound to one runtime and one boot; sequences
only move forward; once the deadline has passed nothing revives it.
"""

from __future__ import annotations

import math
import subprocess
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

MAX_VALID_CAP_S = 600.0
SKEW_TOLERANCE_S = 1.0


class GrantError(ValueError):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


# A clock that keeps counting through suspend: CLOCK_BOOTTIME on Linux;
# CLOCK_MONOTONIC on macOS, which (unlike CLOCK_UPTIME_RAW and Python's
# time.monotonic there) includes sleep, so a desktop that slept with a profile
# open (ADR-006) finds its grant lapsed on waking, like the coordinator does.
SUSPEND_CLOCK = getattr(time, "CLOCK_BOOTTIME", None) or (
    getattr(time, "CLOCK_MONOTONIC", None) if sys.platform == "darwin" else None)


def boottime() -> float:
    """Seconds on the suspend-counting clock, so a paused container or a
    sleeping laptop cannot outlive its grant unnoticed. The agent uses the same
    clock (agent/clock.py)."""
    return time.clock_gettime(SUSPEND_CLOCK) if SUSPEND_CLOCK is not None else time.monotonic()


def kernel_boot_id() -> str:
    """This boot's identity (Linux boot_id, macOS kern.bootsessionuuid, Windows
    BootId). A grant minted in another boot is refused, so a missing value must
    stay missing rather than become a guess."""
    from .. import platform_ops

    return platform_ops.boot_id()


def _number(v: Any) -> float:
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
        raise GrantError("bad_input")
    return float(v)


@dataclass
class GrantState:
    runtime_id: str
    boot_id: str
    clock: Callable[[], float] = boottime
    deadline: float | None = None
    sequence: int = 0
    lapsed: bool = False

    def expired(self, grace_s: float = 0.0) -> bool:
        if self.deadline is not None and self.clock() >= self.deadline:
            self.lapsed = True  # latched: a later grant never revives it
        return self.lapsed and (grace_s == 0.0 or self.clock() >= (self.deadline or 0.0) + grace_s)

    def remaining(self) -> float | None:
        return None if self.deadline is None else self.deadline - self.clock()

    def accept(self, payload: Any) -> None:
        if self.expired():
            raise GrantError("expired")
        if not isinstance(payload, dict):
            raise GrantError("bad_input")
        seq = payload.get("sequence")
        if isinstance(seq, bool) or not isinstance(seq, int):
            raise GrantError("bad_input")
        deadline = _number(payload.get("deadline"))
        max_valid = _number(payload.get("max_valid_s"))
        if payload.get("runtime_id") != self.runtime_id:
            raise GrantError("wrong_runtime")
        if payload.get("boot_id") != self.boot_id:
            raise GrantError("wrong_boot")
        if seq <= self.sequence:
            raise GrantError("stale_sequence")
        if not 0 < max_valid <= MAX_VALID_CAP_S:
            raise GrantError("bad_input")
        now = self.clock()
        if deadline <= now:
            raise GrantError("expired_on_arrival")
        if deadline > now + max_valid + SKEW_TOLERANCE_S:
            raise GrantError("too_far")
        self.sequence, self.deadline = seq, deadline
