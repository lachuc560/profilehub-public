"""The worker daemon (M2-3): one per worker host.

boot   : register -> report images -> reconcile (agent/fencing.py) -> finish
         snapshots left in quarantine by a previous process.
loop   : long-poll the coordinator for commands (ADR-005) and run each in its
         own thread:
  start      launch material (identity, proxy, restore keys) -> agent.start
             (first grant before the container, gates, STARTED -> network ->
             preflight -> READY) -> activate. A failed start gets its stop
             proof right away.
  stop       close operation -> runner close barrier -> pack bound to the
             expected receipt (volume read-only) -> seal under the issued
             data key -> upload via signed URLs -> commit -> stop proof.
             Unclean: no pack, the proof leaves the profile recovery_required.
  checkpoint storage-state overlay on the full the runtime started from.
  identity   a new profile's identity, generated offline in the engine image;
             the coordinator checks it and commits r0 (M2-4).
Checkpoints also run every `checkpoint_every_s` for each live runtime.
Commands are acknowledged after they are handled; a redelivered command is
harmless (start of a stopped runtime is refused by its lease).

    python -m profilehub.agent.worker --config ~/.config/profilehub/worker.toml
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import threading
import time
from dataclasses import dataclass
from typing import Any
from uuid import UUID

from ..coordinator import core, pipeline
from ..coordinator.client import CoordinatorUnavailable
from ..coordinator.core import OVERLAY_FORMAT
from ..coordinator.store import PresignedStore, Quarantine
from .clock import ClockMap
from .fencing import Agent
from .journal import Journal

log = logging.getLogger("profilehub.worker")


@dataclass
class Running:
    grant: core.Grant
    material: dict[str, Any]
    base_full_rev: int
    started_at: float
    last_checkpoint: float
    pending_checkpoint: tuple[UUID, bytes] | None = None  # an operation a failed attempt left open
    close_op: UUID | None = None
    closed: dict[str, Any] | None = None  # the runner's CLOSED answer, once
    packed: tuple[bytes, dict[str, Any]] | None = None


def grant_from(payload: dict[str, Any]) -> core.Grant:
    return core.Grant(UUID(payload["runtime_id"]), UUID(payload["profile_id"]), int(payload["fencing_token"]),
                      payload["worker_id"], payload["worker_boot_id"], int(payload["ttl_s"]),
                      payload.get("base_rev"))


# Refusals after which retrying the same close commit can never succeed.
FINAL_REFUSALS = ("base_mismatch", "operation_finished", "lease_invalid", "no_valid_lease", "runtime_finalized",
                  "snapshot_mismatch", "snapshot_conflict", "artifact_conflict", "artifact_mismatch",
                  "receipt_invalid", "identity_mismatch")


class WorkerDaemon:
    def __init__(self, cfg: Any, coordinator: Any, backend: Any, *, clock: ClockMap, journal: Journal,
                 margin_s: float = 8.0, renew_every_s: float = 10.0, commit_attempts: int = 4,
                 retry_backoff_s: float = 3.0) -> None:
        self.cfg, self.coord, self.backend = cfg, coordinator, backend
        native = getattr(cfg, "backend", "docker") == "native"
        self.agent = Agent(coordinator, cfg.worker_id, clock.boot_id, backend=backend, journal=journal, clock=clock,
                           margin_s=margin_s, renew_every_s=renew_every_s, settle_timeout_s=240,
                           max_concurrent_starts=4 if native else 0,
                           max_concurrent_creates=6 if native else 0)
        self.quarantine = Quarantine(cfg.state_dir / "quarantine")
        self.running: dict[UUID, Running] = {}
        self.events: list[dict[str, Any]] = []
        self.commit_attempts, self.retry_backoff_s = commit_attempts, retry_backoff_s
        self._lock = threading.Lock()
        self._busy: dict[UUID, threading.Lock] = {}
        self._handling: set[str] = set()
        self._reaping: set[UUID] = set()
        self._stop_sem = threading.Semaphore(4)
        self._results: dict[str, dict[str, Any]] = {}

    def _note(self, event: str, **kw: Any) -> None:
        self.events.append({"t": time.time(), "event": event, **kw})
        log.info("%s %s", event, json.dumps(kw, default=str))

    def _runtime_lock(self, rid: UUID) -> threading.Lock:
        with self._lock:
            return self._busy.setdefault(rid, threading.Lock())

    # -- boot --

    def boot(self) -> dict[str, Any]:
        self.agent.register(self.cfg.worker_class, self.cfg.arch)
        digests = self.backend.image_digests()
        cpu_count = self.backend.cpu_count() if hasattr(self.backend, "cpu_count") else None
        self.coord.report_images(self.cfg.worker_id, digests, self.cfg.capacity_slots, cpu_count)
        # Snapshots a previous process sealed but did not commit go first, while their
        # runtime's lease may still be valid; reconcile then proves every stop.
        sweep = self.sweep_quarantine()
        report = self.agent.reconcile()
        report["quarantine"] = sweep
        try:
            self.coord.report_telemetry(self._collect_telemetry())
        except Exception:  # noqa: BLE001 - telemetry is best-effort
            pass
        self._note("booted", images=sorted(digests), reconcile=report)
        return report

    def _collect_telemetry(self) -> dict[str, Any]:
        from ..services import monitor as monitor_service

        targets: list[dict[str, Any]] = []
        with self._lock:
            running_items = list(self.running.items())
        for rid, r in running_items:
            pdir = (
                str(self.backend.profile_dir(f"ph-rt-{rid}"))
                if hasattr(self.backend, "profile_dir")
                else None
            )
            targets.append({
                "runtime_id": str(rid),
                "profile_id": str(r.grant.profile_id),
                "engine": r.material.get("engine"),
                "profile_dir": pdir,
            })
        return monitor_service.collect_host_metrics(state_dir=self.cfg.state_dir, runtime_targets=targets)

    def sweep_quarantine(self) -> list[dict[str, Any]]:
        out = []
        with PresignedStore(self.coord.presign) as store:
            for manifest in pipeline.iter_pending(self.quarantine):
                try:
                    r = pipeline.finish(self.coord, store, self.quarantine, manifest,
                                        workspace_id=UUID(manifest["workspace_id"]))
                    out.append({"operation_id": manifest["operation_id"], "rev": r.rev})
                except Exception as e:  # noqa: BLE001 - kept in quarantine; recovery decides
                    out.append({"operation_id": manifest.get("operation_id"), "error": f"{type(e).__name__}: {e}"[:200]})
        return out

    # -- commands --

    def handle(self, cmd: dict[str, Any]) -> dict[str, Any]:
        """Returns the result to acknowledge, or {"retry": True}: not finished (no
        proof possible yet, coordinator unreachable), so it is not acknowledged
        and the coordinator offers it again."""
        kind, rid = cmd["kind"], UUID(cmd["runtime_id"]) if cmd.get("runtime_id") else None
        try:
            if kind == "start":
                return self.on_start(cmd["payload"])
            if kind == "stop" and rid is not None:
                return self.on_stop(rid)
            if kind == "checkpoint" and rid is not None:
                return self.on_checkpoint(rid)
            if kind == "identity":
                return self.on_identity(cmd["payload"])
            return {"ignored": kind}
        except CoordinatorUnavailable as e:
            self._note("command_deferred", kind=kind, runtime=str(rid), error=str(e)[:120])
            return {"retry": True}
        except Exception as e:  # noqa: BLE001 - reported back, never swallowed silently
            self._note("command_failed", kind=kind, runtime=str(rid), error=f"{type(e).__name__}: {e}"[:300])
            return {"error": f"{type(e).__name__}: {e}"[:300]}

    def on_start(self, payload: dict[str, Any]) -> dict[str, Any]:
        """Any failure after the grant ends in a stop proof from this worker, so the
        profile never waits on a lease that only lapses (REVIEW M2 finding 2)."""
        grant = grant_from(payload)
        rid = grant.runtime_id
        with self._runtime_lock(rid):
            if rid in self.running:
                return {"started": True, "again": True}  # redelivered while it runs
            started, reason, h = False, None, None
            try:
                material = self.coord.launch_material(rid)
                self.backend.prepare(rid, material)
                h = self.agent.start(grant)
                started = bool(h.events) and h.events[-1]["event"] == "started" and h.fenced_reason is None
                if started:
                    remote = self.backend.remote_endpoint(rid) if hasattr(self.backend, "remote_endpoint") else None
                    self.coord.activate(
                        rid,
                        grant.fencing_token,
                        remote_url=remote[0] if remote else None,
                        remote_token=remote[1] if remote else None,
                    )
            except CoordinatorUnavailable:
                raise
            except Exception as e:  # noqa: BLE001 - refused launch, restore refused, docker error, …
                started, reason = False, getattr(e, "code", None) or f"{type(e).__name__}: {e}"[:200]
            if not started:
                if not reason and hasattr(self.backend, "last_failure"):
                    reason = self.backend.last_failure(rid)
                res = self.agent.stop(rid)  # CoordinatorUnavailable here -> retry later
                self.backend.finish(rid)
                self._note("start_failed", runtime=str(rid), reason=reason, proof=res.state or res.withheld,
                           fenced=h.fenced_reason if h is not None else None)
                if res.withheld:
                    return {"retry": True}
                return {"started": False, "reason": reason, "state": res.state}
            plan = material["restore"]["plan"]
            now = time.monotonic()
            self.running[rid] = Running(grant, material, plan["full_rev"], now, now)
            self._note("running", runtime=str(rid), profile=str(grant.profile_id))
            return {"started": True}

    def on_stop(self, rid: UUID) -> dict[str, Any]:
        with self._runtime_lock(rid):
            r = self.running.get(rid)
            h = self.agent.runtimes.get(rid)
            committed = None
            clean_exited = h is not None and getattr(self.backend, "has_clean_close", lambda _h: False)(h)
            if r is not None and h is not None and (
                h.fenced_reason is None or (h.fenced_reason == "runner_grant_lapsed" and clean_exited)
            ):
                committed = self._close_and_commit(r, h)
            res = self.agent.stop(rid)  # CoordinatorUnavailable -> retry; the close state above is kept
            if res.withheld:
                self._note("stop_withheld", runtime=str(rid), reason=res.withheld)
                return {"retry": True}
            self.running.pop(rid, None)
            # Without a committed final full the volume stays (it holds the session; recovery may need it).
            self.backend.finish(rid, keep_volume=committed is None)
            self._note("stopped", runtime=str(rid), state=res.state, committed=committed)
            return {"state": res.state, "withheld": None, "committed_rev": committed}

    def _close_and_commit(self, r: Running, h: Any) -> int | None:
        """close operation -> runner close barrier -> pack -> commit, each step kept
        on `r` so a retried stop resumes instead of redoing. The commit is retried
        a few times (idempotent per operation); None = no final full."""
        g, m = r.grant, r.material
        if r.close_op is None and r.closed is None:
            try:
                r.close_op, _ = self.coord.begin_snapshot_operation(g.runtime_id, g.fencing_token, "close")
                self._drop_abandoned_checkpoint(r)
            except core.CoordinatorError as e:
                self._note("close_op_refused", runtime=str(g.runtime_id), code=e.code)
        if r.closed is None:
            # Grants keep reaching the runner while it closes: a browser can take
            # longer to shut down than one grant lasts (Chromium on a desktop:
            # 2-20 s measured, ADR-006), and a lapse mid-close would kill it
            # unclean. Released once the runner has answered CLOSED (or gone).
            r.closed = self.backend.close(h)
        self.agent.release_runner(g.runtime_id)
        if r.close_op is None or not r.closed.get("clean"):
            self._note("close_unclean", runtime=str(g.runtime_id),
                       detail={k: r.closed.get(k) for k in ("clean", "reason")})
            return None
        if r.packed is None:
            expected = {"runtime_id": str(g.runtime_id), "profile_id": str(g.profile_id),
                        "fencing_token": g.fencing_token, "identity_checksum": m["identity_checksum"],
                        "boot_id": g.worker_boot_id}
            tar, manifest = self.backend.pack(h, expected)
            if tar is None:
                self._note("pack_refused", runtime=str(g.runtime_id), error=manifest.get("error"))
                return None
            r.packed = (tar, manifest)
        tar, manifest = r.packed
        for attempt in range(self.commit_attempts):
            try:
                with PresignedStore(self.coord.presign) as store:
                    result = pipeline.export_and_commit(
                        self.coord, store, self.quarantine, master_key=None, workspace_id=m["restore"]["workspace_id"],
                        profile_id=g.profile_id, operation_id=r.close_op, plaintext=tar, fmt=m["snapshot_format"],
                        engine=m["engine"], engine_build_id=m["engine_build_id"], identity_version=m["identity_version"],
                        receipt=manifest["clean_close"])
                return result.rev
            except core.CoordinatorError as e:
                self._note("close_commit_failed", runtime=str(g.runtime_id), attempt=attempt, code=e.code)
                if e.code in FINAL_REFUSALS:
                    return None
            except Exception as e:  # noqa: BLE001 - store / network: the sealed copy stays in quarantine
                self._note("close_commit_failed", runtime=str(g.runtime_id), attempt=attempt, error=type(e).__name__)
            time.sleep(self.retry_backoff_s * (attempt + 1))
        return None

    def _drop_abandoned_checkpoint(self, r: Running) -> None:
        """The close superseded an unfinished checkpoint (core): its local copy is moot."""
        if r.pending_checkpoint is not None:
            local = self.quarantine.get(r.pending_checkpoint[0])
            if local is not None:
                self.quarantine.remove(local)
            r.pending_checkpoint = None

    def on_checkpoint(self, rid: UUID) -> dict[str, Any]:
        """Export first, then open the operation: a failed export leaves nothing
        open. An operation a failed attempt left open is finished (same content,
        idempotent) before any new one; a close supersedes it otherwise."""
        with self._runtime_lock(rid):
            r = self.running.get(rid)
            h = self.agent.runtimes.get(rid)
            if r is None or h is None or r.close_op is not None:
                return {"skipped": "not running here"}
            g, m = r.grant, r.material
            if r.pending_checkpoint is None:
                state = self.backend.export_overlay(h)
                doc = json.dumps({"format": OVERLAY_FORMAT, "state": state}, sort_keys=True).encode()
                op, _ = self.coord.begin_snapshot_operation(g.runtime_id, g.fencing_token, "checkpoint")
                r.pending_checkpoint = (op, doc)
            op, doc = r.pending_checkpoint
            with PresignedStore(self.coord.presign) as store:
                result = pipeline.export_and_commit(
                    self.coord, store, self.quarantine, master_key=None, workspace_id=m["restore"]["workspace_id"],
                    profile_id=g.profile_id, operation_id=op, plaintext=doc, fmt=OVERLAY_FORMAT, engine=m["engine"],
                    engine_build_id=m["engine_build_id"], identity_version=m["identity_version"],
                    base_full_rev=r.base_full_rev)
            r.pending_checkpoint = None
            r.last_checkpoint = time.monotonic()
            self._note("checkpoint", runtime=str(rid), rev=result.rev)
            return {"rev": result.rev}

    def on_identity(self, payload: dict[str, Any]) -> dict[str, Any]:
        """A new profile: generate its identity in the engine image, hand it over;
        the coordinator checks it against the request and commits r0."""
        identity = self.backend.generate_identity(payload["engine"], payload["request"])
        out = self.coord.submit_identity(payload["profile_id"], identity)
        self._note("identity_submitted", profile=payload["profile_id"], rev=out.get("rev"))
        return {"rev": out.get("rev")}

    # -- loops --

    def _ack(self, cmd_id: str, result: dict[str, Any]) -> None:
        for attempt in range(5):
            try:
                self.coord.ack(cmd_id, result)
                return
            except Exception as e:  # noqa: BLE001 - redelivered later otherwise; handlers are idempotent
                self._note("ack_failed", command=cmd_id, attempt=attempt, error=type(e).__name__)
                time.sleep(min(2 ** attempt, 15))

    def _dispatch(self, cmd: dict[str, Any]) -> None:
        result = self.handle(cmd)
        if result.get("retry"):
            # Not finished (no proof yet, coordinator unreachable): not acked, so it comes back.
            with self._lock:
                self._handling.discard(cmd["id"])
            return
        with self._lock:
            self._results[cmd["id"]] = result
            self._handling.discard(cmd["id"])
        self._ack(cmd["id"], result)

    def shutdown_running(self, timeout_s: float = 90.0) -> None:
        rids = list(self.running)
        if not rids:
            return

        def _stop_one(rid: UUID) -> None:
            try:
                self.on_stop(rid)
            except Exception as e:  # noqa: BLE001 - best-effort clean save on app shutdown
                self._note("shutdown_stop_failed", runtime=str(rid), error=f"{type(e).__name__}: {e}"[:200])

        threads = [threading.Thread(target=_stop_one, args=(rid,), daemon=True) for rid in rids]
        for t in threads:
            t.start()
        deadline = time.monotonic() + timeout_s
        for t in threads:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            t.join(timeout=remaining)

    def run(self, stop: threading.Event, poll_s: float = 20.0) -> None:
        threading.Thread(target=self._checkpoints, args=(stop,), daemon=True, name="ph-checkpoints").start()
        threading.Thread(target=self._telemetry_loop, args=(stop,), daemon=True, name="ph-telemetry").start()
        while not stop.is_set():
            try:
                cmds = self.coord.poll(poll_s)
            except Exception as e:  # noqa: BLE001 - coordinator unreachable: leases run out on their own
                self._note("poll_failed", error=type(e).__name__)
                stop.wait(2.0)
                continue
            for cmd in cmds:
                with self._lock:
                    done = self._results.get(cmd["id"])
                    running = cmd["id"] in self._handling
                    if done is None and not running:
                        self._handling.add(cmd["id"])
                if done is not None:  # handled here before, the ack was lost: acknowledge again
                    threading.Thread(target=self._ack, args=(cmd["id"], done), daemon=True).start()
                elif not running:
                    threading.Thread(target=self._dispatch, args=(cmd,), daemon=True,
                                     name=f"ph-cmd-{cmd['kind']}").start()

    def _telemetry_loop(self, stop: threading.Event) -> None:
        while not stop.wait(5.0):
            try:
                self.coord.report_telemetry(self._collect_telemetry())
            except Exception:  # noqa: BLE001 - never disrupt commands or leases
                pass

    def _reap_async(self, rid: UUID) -> None:
        try:
            with self._stop_sem:
                self.on_stop(rid)
        except Exception as e:  # noqa: BLE001
            self._note("fenced_reap_failed", runtime=str(rid), error=f"{type(e).__name__}: {e}"[:200])
        finally:
            with self._lock:
                self._reaping.discard(rid)

    def _checkpoints(self, stop: threading.Event) -> None:
        exit_event = getattr(self.backend, "exit_event", None)
        while not stop.is_set():
            if exit_event is not None:
                exit_event.wait(timeout=0.25)
                if exit_event.is_set():
                    exit_event.clear()
            elif stop.wait(0.25):
                break
            if stop.is_set():
                break
            for rid in list(self.running):
                h = self.agent.runtimes.get(rid)
                exited = h is not None and getattr(self.backend, "has_exited", lambda _h: False)(h)
                if h is not None and (h.fenced_reason is not None or exited):
                    with self._lock:
                        if rid in self._reaping:
                            continue
                        self._reaping.add(rid)
                    threading.Thread(target=self._reap_async, args=(rid,), daemon=True, name="ph-reap").start()
            due = [rid for rid, r in list(self.running.items())
                   if time.monotonic() - r.last_checkpoint >= self.cfg.checkpoint_every_s]
            for rid in due:
                try:
                    self.on_checkpoint(rid)
                except Exception as e:  # noqa: BLE001
                    self._note("checkpoint_failed", runtime=str(rid), error=f"{type(e).__name__}: {e}"[:200])


def main(argv: list[str] | None = None) -> int:
    from ..coordinator.client import HttpCoordinator
    from . import clock as C
    from .config import load
    from .runtime_backend import DockerRuntimeBackend

    ap = argparse.ArgumentParser(prog="profilehub.agent.worker")
    ap.add_argument("--config", required=True)
    ap.add_argument("--docker-vm-clock", help="DEV on macOS: a helper container whose kernel is the runners'")
    ap.add_argument("--page-control", action="store_true", help="DEV/E2E: enable the runner's page API")
    ap.add_argument("--dev-control-dir", help="DEV/E2E only: leave each runner's control token here (0600)")
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    os.umask(0o077)
    cfg = load(args.config)
    cfg.state_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    coord = HttpCoordinator(cfg.coordinator_url, cfg.token())
    if args.docker_vm_clock:
        C.follow_docker_vm()
    clock = C.ClockMap(C.docker_vm_clock(args.docker_vm_clock) if args.docker_vm_clock else C.local_worker_clock,
                       samples=9)
    from pathlib import Path

    control_dir = Path(args.dev_control_dir) if args.dev_control_dir else None
    if cfg.backend == "native":  # desktop agent on the person's Mac / PC (ADR-006)
        from .native_backend import NativeRuntimeBackend

        backend = NativeRuntimeBackend(cfg, coord, page_control=args.page_control, dev_control_dir=control_dir)
    else:
        backend = DockerRuntimeBackend(cfg, coord, page_control=args.page_control, dev_control_dir=control_dir)
    daemon = WorkerDaemon(cfg, coord, backend, clock=clock, journal=Journal(cfg.state_dir / "journal"))
    stop = threading.Event()
    from ..coordinator.client import CoordinatorUnavailable

    while True:  # the coordinator may not be up yet: nothing runs until this worker has reconciled
        try:
            daemon.boot()
            break
        except CoordinatorUnavailable:
            log.warning("coordinator not reachable; retrying")
            time.sleep(2.0)
    try:
        daemon.run(stop)
    except KeyboardInterrupt:
        stop.set()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
