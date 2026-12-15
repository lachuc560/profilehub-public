"""Tests for desktop launch concurrency limiting and failure reason propagation."""

from __future__ import annotations

import threading
import time
import uuid
from pathlib import Path

from profilehub.agent.clock import ClockMap
from profilehub.agent.docker import ContainerState
from profilehub.agent.fencing import Agent
from profilehub.agent.journal import Journal
from profilehub.agent.native_backend import NativeRuntimeBackend
from profilehub.agent.runtime_backend import Live
from profilehub.coordinator.client import DbCoordinator
from profilehub.coordinator.core import Grant, RenewAck
from profilehub.agent.fencing import StopResult


class _FakeCoord(DbCoordinator):
    def __init__(self) -> None:
        super().__init__(lambda: None)  # type: ignore[arg-type]

    def renew(self, runtime_id, fencing_token, boot_id, seq):
        return RenewAck(accepted=True, ttl_s=30, sequence=seq, reason=None)

    def mark_fenced(self, runtime_id, reason):
        return None

    def revoke_start(self, runtime_id):
        return None

    def confirm_stop(self, runtime_id, evidence):
        return "ready"


class _FakeBackend:
    def __init__(self, start_delay_s: float = 0.08) -> None:
        self.start_delay_s = start_delay_s
        self.lock = threading.Lock()
        self.active_starts = 0
        self.peak_starts = 0
        self.started_ids: list[str] = []

    def create(self, h) -> None:
        return None

    def start(self, h, grant) -> bool:
        with self.lock:
            self.active_starts += 1
            self.peak_starts = max(self.peak_starts, self.active_starts)
            self.started_ids.append(str(h.grant.runtime_id))
        try:
            time.sleep(self.start_delay_s)
            return True
        finally:
            with self.lock:
                self.active_starts -= 1

    def push_grant(self, h, grant) -> bool:
        return True

    def inspect(self, name: str) -> ContainerState:
        return ContainerState.ABSENT

    def kill(self, name: str) -> str:
        return "not_running"

    def remove(self, name: str) -> str:
        return "removed"


def _make_agent(tmp_path: Path, backend: _FakeBackend, *, max_concurrent_starts: int) -> Agent:
    clock = ClockMap(lambda: (time.monotonic(), "boot-1"), samples=1)
    journal = Journal(tmp_path / "journal")
    return Agent(
        _FakeCoord(),
        "w-test",
        "boot-1",
        backend=backend,
        journal=journal,
        clock=clock,
        margin_s=4.0,
        renew_every_s=5.0,
        max_concurrent_starts=max_concurrent_starts,
    )


def test_agent_limits_concurrent_starts_to_two(tmp_path: Path) -> None:
    backend = _FakeBackend(start_delay_s=0.1)
    agent = _make_agent(tmp_path, backend, max_concurrent_starts=2)

    handles = []
    threads = []
    for _ in range(4):
        g = Grant(uuid.uuid4(), uuid.uuid4(), 1, "w-test", "boot-1", 30, 0)

        def run(grant=g) -> None:
            handles.append(agent.start(grant))

        t = threading.Thread(target=run)
        threads.append(t)
        t.start()

    for t in threads:
        t.join(timeout=10)
        assert not t.is_alive()

    assert len(handles) == 4
    assert all(h.events and h.events[-1]["event"] == "started" for h in handles)
    assert backend.peak_starts <= 2
    assert len(backend.started_ids) == 4

    for h in handles:
        agent.stop(h.grant.runtime_id)


def test_agent_revoked_while_waiting_on_start_semaphore(tmp_path: Path) -> None:
    backend = _FakeBackend(start_delay_s=0.3)
    agent = _make_agent(tmp_path, backend, max_concurrent_starts=1)

    g1 = Grant(uuid.uuid4(), uuid.uuid4(), 1, "w-test", "boot-1", 30, 0)
    g2 = Grant(uuid.uuid4(), uuid.uuid4(), 1, "w-test", "boot-1", 30, 0)

    t1 = threading.Thread(target=lambda: agent.start(g1))
    t1.start()
    time.sleep(0.05)

    res2 = []
    t2 = threading.Thread(target=lambda: res2.append(agent.start(g2)))
    t2.start()
    time.sleep(0.05)

    # Stop g2 while it is waiting for g1 to release the semaphore.
    agent.stop(g2.runtime_id)

    t1.join(timeout=10)
    t2.join(timeout=10)
    assert str(g2.runtime_id) not in backend.started_ids
    assert len(res2) == 1
    assert res2[0].events[-1]["event"] == "not_started"
    agent.stop(g1.runtime_id)


def test_native_backend_records_last_failure_reason(tmp_path: Path) -> None:
    backend = object.__new__(NativeRuntimeBackend)
    rid = uuid.uuid4()
    live = Live({"engine": "aliasmode_firefox", "profile_id": str(uuid.uuid4())})
    live.fail_reason = "proxy_preflight_failed: probe_error"
    backend.live = {str(rid): live}

    assert backend.last_failure(rid) == "proxy_preflight_failed: probe_error"
    assert backend.last_failure(uuid.uuid4()) is None
