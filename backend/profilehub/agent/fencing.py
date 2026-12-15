"""Worker-agent side of the runtime lease (CLOUD_SYNC_DESIGN §5.3-§5.6,
REVIEW_V4_FOLLOWUP V4-01).

The rules it implements:

- No container is created before the first grant: the first renewal is sent,
  its ACK received, and the deadline `t_send + TTL - margin` computed on a
  clock that keeps running through suspend (CLOCK_BOOTTIME; the monotonic
  clock on a DEV Mac host).
- Grants reach the runner as an ABSOLUTE deadline on the worker's boot clock
  plus its boot id (agent/clock.py); the runner's deadman enforces it from
  the moment it starts, also during browser startup.
- One renewal in flight on its own thread; the deadline is checked every
  100 ms and grant pushes to the runner run outside the runtime lock, so a
  slow coordinator, a slow exec or a lost answer never delays the kill.
- The agent also tracks the deadline the runner actually holds. If grants
  stop reaching the runner (paused or wedged container), the runner's deadman
  ends it at that deadline, and the agent fences the runtime at the same
  moment instead of renewing a lease for a runtime that is gone.
- Start and stop meet at a create gate and a start gate. Each intent is
  fsynced in the journal before the container can exist / can run; a revoked
  or fenced runtime passes neither; a stop waits until any create in flight
  has settled, removes the container and only then proves it is gone. A
  runtime whose container never ran says so (`never_started`): its profile
  data was never touched.
- A container state Docker does not answer clearly is UNKNOWN and never
  becomes a stop proof. An agent restarted on the same boot reconciles from
  its journal, Docker labels and the coordinator before taking any start.

`Net` lets tests drop requests, drop or delay ACKs, or freeze the agent
without touching the coordinator.
"""

from __future__ import annotations

import contextlib
import math
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Protocol
from uuid import UUID

from ..coordinator import core
from ..coordinator.client import CoordinatorUnavailable, as_client
from .clock import CLOCK, ClockMap, now_s  # noqa: F401  (CLOCK re-exported for reports)
from .docker import ContainerState
from .journal import Journal


@dataclass
class Net:
    """Fault switches between this agent and the coordinator."""

    drop_requests: bool = False  # partition: the coordinator never sees the renewal
    drop_acks: bool = False  # the coordinator renews, the answer is lost
    ack_delay_s: float = 0.0  # the answer arrives late
    frozen: bool = False  # in-process stand-in for a stopped agent (the S1.6 spike also SIGSTOPs a real one)


@dataclass
class RuntimeHandle:
    grant: core.Grant
    name: str
    deadline: float = 0.0
    sequence: int = 0
    revoked: bool = False
    fenced_reason: str | None = None
    create_state: str = "none"  # none -> creating -> created | failed
    start_attempted: bool = False  # set (and journalled) before the container is ever started
    runner_deadline: float | None = None  # agent clock: the latest deadline the runner is known to hold
    runner_released: bool = False  # the runner was closed on purpose: no grant to push, nothing to lapse
    events: list[dict[str, Any]] = field(default_factory=list)
    lock: threading.Lock = field(default_factory=threading.Lock)
    cond: threading.Condition = field(init=False)
    done: threading.Event = field(default_factory=threading.Event)
    push_wanted: threading.Event = field(default_factory=threading.Event)
    threads: list[threading.Thread] = field(default_factory=list)

    def __post_init__(self) -> None:
        self.cond = threading.Condition(self.lock)

    @property
    def container(self) -> str | None:
        return self.name if self.create_state in ("created", "failed") else None


class RuntimeBackend(Protocol):
    """What the agent needs from the container layer (docker in DEV/production)."""

    def create(self, h: RuntimeHandle) -> None: ...  # synchronous: returns once the container exists, not started
    def start(self, h: RuntimeHandle, grant: dict[str, Any]) -> bool: ...  # start it with this grant; wait READY
    def push_grant(self, h: RuntimeHandle, grant: dict[str, Any]) -> bool: ...
    def inspect(self, name: str) -> ContainerState: ...
    def kill(self, name: str) -> str: ...
    def remove(self, name: str) -> str: ...
    def list_managed(self, worker_id: str) -> list[tuple[str, str]]: ...


@dataclass
class StopResult:
    state: str | None  # the profile's state after the proof, or None when withheld
    withheld: str | None = None
    evidence: dict[str, Any] | None = None


class Agent:
    def __init__(self, coordinator: Any, worker_id: str, boot_id: str, *, backend: RuntimeBackend, journal: Journal,
                 clock: ClockMap, margin_s: float = 8.0, renew_every_s: float = 10.0,
                 settle_timeout_s: float = 120.0, max_concurrent_starts: int = 0,
                 max_concurrent_creates: int = 0) -> None:
        # A CoordinatorClient (ADR-005); a bare transaction factory is wrapped (DEV/spikes).
        self.coord = as_client(coordinator)
        self.worker_id, self.boot_id = worker_id, boot_id
        self.backend, self.journal, self.clock = backend, journal, clock
        self.instance = journal.instance
        self.margin, self.every, self.settle_timeout = margin_s, renew_every_s, settle_timeout_s
        self._start_sem = threading.Semaphore(max_concurrent_starts) if max_concurrent_starts > 0 else None
        self._create_sem = threading.Semaphore(max_concurrent_creates) if max_concurrent_creates > 0 else None
        self.remove_confirm_s = 15.0
        self.net = Net()
        self.runtimes: dict[UUID, RuntimeHandle] = {}
        self._stopped: set[UUID] = set()
        self._lock = threading.Lock()

    @staticmethod
    def container_name(runtime_id: UUID | str) -> str:
        return f"ph-rt-{runtime_id}"

    # -- coordinator calls through the fault shim --

    def _renew_rpc(self, h: RuntimeHandle, seq: int) -> core.RenewAck | None:
        if self.net.drop_requests:
            return None
        try:
            ack = self.coord.renew(h.grant.runtime_id, h.grant.fencing_token, self.boot_id, seq)
        except CoordinatorUnavailable:
            return None  # no answer: the deadline keeps running
        if self.net.drop_acks:
            return None
        if self.net.ack_delay_s:
            time.sleep(self.net.ack_delay_s)
        return ack

    def _log(self, h: RuntimeHandle, event: str, **kw: Any) -> None:
        h.events.append({"t": time.time(), "event": event, **kw})

    def grant_payload(self, h: RuntimeHandle) -> dict[str, Any]:
        """The grant as the runner enforces it. Caller holds h.lock."""
        # Rounded DOWN: the runner's deadline must never be later than the agent's.
        return {"sequence": h.sequence, "deadline": math.floor(self.clock.to_worker(h.deadline) * 1000) / 1000,
                "boot_id": self.clock.boot_id, "runtime_id": str(h.grant.runtime_id), "max_valid_s": h.grant.ttl_s}

    # -- registration and reconcile --

    def register(self, worker_class: str, arch: str) -> None:
        host_os = getattr(self.backend, "host_os", "linux")  # the native backend runs on macOS / Windows (ADR-006)
        if host_os == "linux":
            self.coord.register_worker(self.worker_id, worker_class, arch, self.boot_id, self.instance)
        else:
            self.coord.register_worker(self.worker_id, worker_class, arch, self.boot_id, self.instance, host_os=host_os)

    def reconcile(self) -> dict[str, Any]:
        """Make the worker's containers match what this agent can vouch for:
        nothing. Remove every container it owns, then prove each runtime the
        journal or the coordinator still holds against this worker."""
        report: dict[str, Any] = {"killed_previous_agent_group": self.journal.kill_previous_agent_group(),
                                  "removed": [], "proofs": {}, "withheld": {}}
        managed = self.backend.list_managed(self.worker_id)  # raises if Docker does not answer
        for name, _rid in managed:
            outcome = self.backend.remove(name)
            if outcome == "error":
                raise RuntimeError(f"cannot remove {name}; reconcile stops")
            report["removed"].append(name)
        held = self.coord.reconcile_held(self.worker_id, self.boot_id, self.instance)
        ids = {str(r["id"]) for r in held} | set(self.journal.ids()) | {rid for _, rid in managed if rid}
        boots = {str(r["id"]): r["worker_boot_id"] for r in held}
        # A runtime that never reached final_committed still holds the only copy of the
        # session (cookies in the clear): record its volume instead of letting the next
        # launch overwrite it. Nothing reads kept-volumes yet (HANDOFF §"chưa xong").
        verdicts = {str(r["id"]): r.get("data_state") for r in held}
        for rid in sorted(ids):
            res = self.stop(UUID(rid), old_boot=boots.get(rid), reconciled=True)
            (report["proofs"] if res.withheld is None else report["withheld"])[rid] = res.state or res.withheld
            if res.withheld is None:
                self.backend.finish(UUID(rid), keep_volume=verdicts.get(rid) != "final_committed")
        return report

    # -- start --

    def start(self, grant: core.Grant) -> RuntimeHandle:
        rid = grant.runtime_id
        with self._lock:
            existing = self.runtimes.get(rid)
            if existing is not None:
                self._log(existing, "duplicate_start_ignored")
                return existing  # a duplicate start never creates a second container
            h = RuntimeHandle(grant, self.container_name(rid))
            self.runtimes[rid] = h
            if rid in self._stopped:
                h.revoked = True
            else:
                self.journal.put(rid, {"runtime_id": str(rid), "profile_id": str(grant.profile_id),
                                       "fencing_token": grant.fencing_token, "boot_id": self.boot_id,
                                       "container": h.name, "create_state": "none"})
        with h.lock:
            if h.revoked:
                self._log(h, "start_refused", reason="revoked")
                h.done.set()
                return h
            h.sequence = 1
        t_send = now_s()
        ack = self._renew_rpc(h, 1)
        with h.lock:
            if ack is None or not ack.accepted:
                self._log(h, "start_refused", reason=ack.reason if ack else "no_ack")
                h.revoked = True
                h.done.set()
                return h
            h.deadline = t_send + ack.ttl_s - self.margin
            if now_s() >= h.deadline:
                self._log(h, "start_refused", reason="grant_expired_on_arrival")
                h.revoked = True
                h.done.set()
                return h
        # Renewals run while the browser starts: a slow start keeps its grant,
        # and a start that outlives it is fenced like any runtime.
        for target in (self._renew_loop, self._pusher):
            t = threading.Thread(target=target, args=(h,), daemon=True)
            h.threads.append(t)
            t.start()

        # The create gate: the intent is durable before any container can exist.
        create_acquired = False
        if self._create_sem is not None:
            while not create_acquired:
                with h.lock:
                    if h.revoked or h.fenced_reason:
                        break
                create_acquired = self._create_sem.acquire(timeout=0.5)
        try:
            with h.lock:
                if h.revoked or h.fenced_reason:
                    self._log(h, "create_refused", reason=h.fenced_reason or "revoked")
                    return h
                h.create_state = "creating"
                self.journal.update(rid, create_state="creating")
            try:
                self.backend.create(h)
                created_ok = True
            except Exception as e:  # noqa: BLE001 - the container may or may not exist: stop inspects it
                created_ok = False
                self._log(h, "create_failed", error=f"{type(e).__name__}: {str(e)[:200]}")
        finally:
            if create_acquired:
                self._create_sem.release()
        acquired = False
        if created_ok and self._start_sem is not None:
            acquired = self._start_sem.acquire(blocking=False)
            if not acquired:
                with contextlib.suppress(Exception):
                    getattr(self.backend, "on_waiting_slot", lambda _h: None)(h)
            while not acquired:
                with h.lock:
                    if h.revoked or h.fenced_reason:
                        break
                acquired = self._start_sem.acquire(timeout=0.5)
        try:
            with h.lock:
                h.create_state = "created" if created_ok else "failed"
                abort = h.revoked or h.fenced_reason or not created_ok
                if not abort:
                    h.start_attempted = True  # the start gate: decided under the same lock a stop takes
                self.journal.update(rid, create_state=h.create_state, start_attempted=h.start_attempted)
                h.cond.notify_all()
                payload = None if abort else self.grant_payload(h)
                if payload is not None:
                    h.runner_deadline = h.deadline
                revoked_only = h.revoked and not h.fenced_reason and created_ok
            if abort:
                if revoked_only:
                    # The stop that revoked it waits for this create and removes the container itself.
                    self._log(h, "not_started", reason="revoked")
                    return h
                outcome = self.backend.remove(h.name)
                self._log(h, "removed_before_start", reason=h.fenced_reason or "create_failed", outcome=outcome)
                if not created_ok:
                    self._fence(h, "create_failed")
                return h
            ready = self.backend.start(h, payload)
        finally:
            if acquired:
                self._start_sem.release()
        with h.lock:
            late = h.revoked or h.fenced_reason
            fenced = h.fenced_reason
        if late:
            if fenced:
                outcome = self.backend.remove(h.name)  # fenced while it was starting
                self._log(h, "removed_after_start", reason=fenced, outcome=outcome)
            else:
                self._log(h, "start_interrupted", reason="revoked")  # the stop removes it
            return h
        self._log(h, "started" if ready else "start_failed", deadline_in=round(h.deadline - now_s(), 2))
        if not ready:
            self._fence(h, "start_failed")
        return h

    def _fence(self, h: RuntimeHandle, reason: str, due: float | None = None) -> None:
        """Kill first, report afterwards. Never called with h.lock held."""
        with h.lock:
            if h.fenced_reason is not None:
                return
            h.fenced_reason = reason
        outcome = self.backend.kill(h.name)  # if a create is still running, the gate removes it afterwards
        h.done.set()
        self._log(h, "fenced", reason=reason, kill=outcome,
                  late_by_s=round(now_s() - due, 3) if due is not None else None)
        try:
            if not self.net.drop_requests:
                self.coord.mark_fenced(h.grant.runtime_id, reason)
        except Exception as e:  # noqa: BLE001 - the coordinator may be unreachable; the kill already happened
            self._log(h, "report_failed", error=type(e).__name__)

    def _pusher(self, h: RuntimeHandle) -> None:
        """Sends the latest grant to the runner, outside every lock."""
        while not h.done.is_set():
            if not h.push_wanted.wait(0.5):
                continue
            h.push_wanted.clear()
            with h.lock:
                if h.revoked or h.fenced_reason or h.create_state != "created" or h.runner_released:
                    continue
                payload = self.grant_payload(h)
                pushed_deadline = h.deadline
            ok = self.backend.push_grant(h, payload)
            if ok:
                with h.lock:
                    h.runner_deadline = max(h.runner_deadline or 0.0, pushed_deadline)
            else:
                if getattr(self.backend, "has_exited", lambda _h: False)(h):
                    return
                with h.lock:
                    should_retry = (
                        not h.done.is_set()
                        and not h.revoked
                        and not h.fenced_reason
                        and not h.runner_released
                        and h.deadline > (h.runner_deadline or 0.0)
                    )
                if should_retry and not h.done.wait(0.5):
                    h.push_wanted.set()
            self._log(h, "grant_pushed" if ok else "grant_push_failed", seq=payload["sequence"],
                      worker_deadline=payload["deadline"])

    def _renew_loop(self, h: RuntimeHandle) -> None:
        """Deadline checked every 100 ms; at most one renewal in flight, run on
        its own thread so a slow or lost answer never delays the kill."""
        next_renew = now_s() + 1.0
        inflight: dict[str, Any] | None = None
        while not h.done.is_set():
            time.sleep(0.1)
            if self.net.frozen:
                continue  # a stopped process does nothing at all
            with h.lock:
                if h.revoked or h.fenced_reason:
                    return
                now = now_s()
                passed = now >= h.deadline
                runner_lapsed = (h.runner_deadline is not None and now >= h.runner_deadline
                                 and not h.runner_released)
                deadline, runner_deadline = h.deadline, h.runner_deadline
            if passed:
                self._fence(h, "deadline_passed", due=deadline)
                return
            if runner_lapsed:
                if getattr(self.backend, "has_exited", lambda _h: False)(h):
                    return
                # Its deadman stops it now: do not keep renewing a lease for a dead runtime.
                self._fence(h, "runner_grant_lapsed", due=runner_deadline)
                return
            if inflight is not None and inflight["done"].is_set():
                ack, seq, t_send = inflight["ack"], inflight["seq"], inflight["t_send"]
                inflight = None
                refused = None
                with h.lock:
                    arrived = now_s()
                    if ack is None:
                        self._log(h, "renew_lost", seq=seq)
                    elif not ack.accepted:
                        refused = ack.reason
                    elif ack.sequence != h.sequence or arrived >= h.deadline:
                        self._log(h, "late_ack_ignored", seq=seq)
                    else:
                        h.deadline = t_send + ack.ttl_s - self.margin
                        self._log(h, "renewed", seq=seq, deadline_in=round(h.deadline - arrived, 2))
                        h.push_wanted.set()
                if refused is not None:
                    self._fence(h, f"renew_refused:{refused}")
                    return
            if inflight is None and now_s() >= next_renew:
                next_renew = now_s() + self.every
                with h.lock:
                    h.sequence += 1
                    req = {"seq": h.sequence, "t_send": now_s(), "ack": None, "done": threading.Event()}

                def call(r: dict[str, Any] = req) -> None:
                    try:
                        r["ack"] = self._renew_rpc(h, r["seq"])
                    except Exception:  # noqa: BLE001 - coordinator unreachable counts as no ACK
                        r["ack"] = None
                    r["done"].set()

                threading.Thread(target=call, daemon=True).start()
                inflight = req

    def release_runner(self, runtime_id: UUID) -> None:
        """The worker is closing the runner on purpose (close barrier, then
        pack and commit while the lease is still renewed). Stop pushing grants
        and stop expecting the runner to hold one; the lease deadline still
        fences everything if the coordinator stops answering."""
        h = self.runtimes.get(runtime_id)
        if h is not None:
            with h.lock:
                h.runner_released = True
            self._log(h, "runner_released")

    # -- stop --

    def stop(self, runtime_id: UUID, close: Callable[[RuntimeHandle], None] | None = None, *,
             old_boot: str | None = None, reconciled: bool = False) -> StopResult:
        """Revoke the start, let any create in flight settle, remove the
        container, prove it is gone, report the proof. Withholds the proof
        whenever it cannot be sure."""
        self.coord.revoke_start(runtime_id)
        with self._lock:
            self._stopped.add(runtime_id)
            h = self.runtimes.get(runtime_id)
        name = self.container_name(runtime_id)
        entry = self.journal.get(runtime_id)
        if h is not None:
            with h.lock:
                h.revoked = True
                end = time.monotonic() + self.settle_timeout
                while h.create_state == "creating":
                    left = end - time.monotonic()
                    if left <= 0:
                        return StopResult(None, "launch_unsettled")
                    h.cond.wait(left)
                attempted = h.create_state != "none"
                started = h.start_attempted
        else:
            # No live handle (agent restarted): only the fsynced journal can say
            # whether a create or a start was attempted. No entry is NOT evidence
            # of "never" (V5-02): the coordinator decides from its own grant record.
            attempted = entry is None or entry.get("create_state", "none") != "none"
            started = entry is None or entry.get("start_attempted", True) is not False
        before = self.backend.inspect(name)
        if before is ContainerState.UNKNOWN:
            return StopResult(None, "docker_unknown")
        if before is ContainerState.RUNNING and close is not None and h is not None:
            close(h)
        outcome, after = self._remove_and_confirm(name, self.remove_confirm_s)
        if after is ContainerState.UNKNOWN:
            return StopResult(None, "docker_unknown")
        if after is not ContainerState.ABSENT:
            return StopResult(None, "remove_failed" if outcome == "error" else f"container_{after.value}")
        journalled = h is not None or entry is not None  # start() journals before its first renewal
        observed_running = before is ContainerState.RUNNING
        evidence = {"kind": "same_boot" if old_boot in (None, self.boot_id) else "new_boot",
                    "worker_id": self.worker_id, "worker_boot_id": self.boot_id, "runtime_id": str(runtime_id),
                    "agent_instance": self.instance, "start_revoked": True, "container_running": False,
                    "container": name, "container_state": "absent", "remove_outcome": outcome,
                    "observed_running": observed_running, "observed_before_remove": before.value,
                    "journal_entry": journalled,
                    # Positive evidence only: a durable record, no contradicting observation.
                    "never_created": journalled and not attempted and before is ContainerState.ABSENT,
                    "never_started": journalled and not started and not observed_running,
                    "reconciled": reconciled}
        state = self.coord.confirm_stop(runtime_id, evidence)
        if h is not None:
            h.done.set()
        self.journal.remove(runtime_id)
        return StopResult(state, None, evidence)

    def _remove_and_confirm(self, name: str, within_s: float = 15.0) -> tuple[str, ContainerState]:
        """Remove, then require Docker to say the container is gone. A removal
        already in progress elsewhere is transient: look again for a while."""
        end = time.monotonic() + within_s
        while True:
            outcome = self.backend.remove(name)
            after = self.backend.inspect(name)
            if after in (ContainerState.ABSENT, ContainerState.UNKNOWN) or time.monotonic() >= end:
                return outcome, after
            time.sleep(0.5)

    def shutdown(self) -> None:
        """Stop this agent's threads without touching containers (a crash, as
        far as the worker is concerned)."""
        for h in self.runtimes.values():
            h.done.set()
            with h.lock:
                h.revoked = True
        self.journal.close()
