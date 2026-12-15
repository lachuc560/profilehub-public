"""Host & worker resource telemetry and System Monitor service (CPU, RAM, disk, per-runtime usage)."""

from __future__ import annotations

import platform
import socket
import threading
import time
from collections import deque
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import psutil
import psycopg
from psycopg.types.json import Jsonb

from ..coordinator.placement import WORKER_FRESH_S
from . import rbac
from .common import Ctx

# Prime psutil's internal CPU percent baseline once at import so interval=None is non-blocking.
try:
    psutil.cpu_percent(interval=None)
except Exception:
    pass

_HISTORY_LEN = 60
_HISTORY_LOCK = threading.Lock()
_HISTORY: dict[str, deque[dict[str, Any]]] = {}


def _safe_float(value: Any, default: float = 0.0) -> float:
    try:
        return round(float(value), 1)
    except (TypeError, ValueError):
        return default


def _safe_int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def record_sample(key: str, metrics: dict[str, Any], active_runtimes: int = 0) -> None:
    """Append a compact telemetry point to the in-memory rolling history."""
    point = {
        "t": metrics.get("sampled_at") or datetime.now(UTC).isoformat(),
        "cpu_percent": _safe_float(metrics.get("cpu_percent")),
        "memory_percent": _safe_float(metrics.get("memory_percent")),
        "disk_percent": _safe_float(metrics.get("disk_percent")),
        "active_runtimes": _safe_int(active_runtimes),
    }
    with _HISTORY_LOCK:
        buf = _HISTORY.get(key)
        if buf is None:
            buf = deque(maxlen=_HISTORY_LEN)
            _HISTORY[key] = buf
        buf.append(point)


def history_for(key: str) -> list[dict[str, Any]]:
    with _HISTORY_LOCK:
        return list(_HISTORY.get(key, ()))


def _measure_runtimes(runtime_targets: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Aggregate RSS memory and CPU% for each active browser runtime on this host."""
    targets = [t for t in runtime_targets if t.get("profile_dir")]
    if not targets:
        return []
    acc: dict[str, dict[str, Any]] = {
        str(t["runtime_id"]): {
            "runtime_id": str(t["runtime_id"]),
            "profile_id": str(t.get("profile_id") or ""),
            "profile_name": str(t.get("profile_name") or ""),
            "engine": str(t.get("engine") or ""),
            "pid_count": 0,
            "rss_bytes": 0,
            "cpu_percent": 0.0,
        }
        for t in targets
    }
    dir_pairs = [(str(t["runtime_id"]), str(t["profile_dir"])) for t in targets]
    for proc in psutil.process_iter(["pid", "cmdline", "memory_info", "cpu_percent"]):
        try:
            info = proc.info
            cmd = info.get("cmdline") or []
            if not cmd:
                continue
            joined = " ".join(cmd)
            for rid, pdir in dir_pairs:
                if pdir in joined:
                    entry = acc[rid]
                    entry["pid_count"] += 1
                    mem = info.get("memory_info")
                    if mem is not None:
                        entry["rss_bytes"] += int(mem.rss)
                    cpu = info.get("cpu_percent")
                    if cpu is not None:
                        entry["cpu_percent"] += float(cpu)
                    break
        except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
            continue
    for entry in acc.values():
        entry["cpu_percent"] = round(entry["cpu_percent"], 1)
    return list(acc.values())


def collect_host_metrics(
    *,
    state_dir: Path | None = None,
    runtime_targets: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Collect non-blocking CPU, RAM, disk, and optional per-runtime process metrics."""
    vm = psutil.virtual_memory()
    disk_target = state_dir if state_dir is not None and state_dir.exists() else Path(Path.cwd().anchor or "/")
    disk = psutil.disk_usage(str(disk_target))
    try:
        uptime_s = max(0, int(time.time() - psutil.boot_time()))
    except Exception:
        uptime_s = 0
    runtimes = _measure_runtimes(runtime_targets or []) if runtime_targets else []
    return {
        "sampled_at": datetime.now(UTC).isoformat(),
        "hostname": socket.gethostname(),
        "platform": platform.platform(),
        "uptime_s": uptime_s,
        "cpu_percent": round(float(psutil.cpu_percent(interval=None)), 1),
        "cpu_count_logical": psutil.cpu_count(logical=True) or 0,
        "cpu_count_physical": psutil.cpu_count(logical=False) or 0,
        "memory_total_bytes": int(vm.total),
        "memory_used_bytes": int(vm.used),
        "memory_available_bytes": int(vm.available),
        "memory_percent": round(float(vm.percent), 1),
        "disk_path": str(disk_target),
        "disk_total_bytes": int(disk.total),
        "disk_used_bytes": int(disk.used),
        "disk_free_bytes": int(disk.free),
        "disk_percent": round(float(disk.percent), 1),
        "runtimes": runtimes,
    }


def save_worker_telemetry(conn: psycopg.Connection, worker_id: str, payload: dict[str, Any]) -> None:
    """Persist the latest telemetry snapshot for a worker and record rolling history."""
    if not isinstance(payload, dict):
        return
    clean = dict(payload)
    clean.setdefault("sampled_at", datetime.now(UTC).isoformat())
    conn.execute(
        "UPDATE worker SET telemetry = %s, telemetry_at = now(), last_seen_at = now() WHERE id = %s",
        (Jsonb(clean), worker_id),
    )
    record_sample(worker_id, clean, len(clean.get("runtimes") or []))


def _compute_alerts(telemetry: dict[str, Any] | None, online: bool) -> list[dict[str, str]]:
    if not online or not telemetry:
        return []
    alerts: list[dict[str, str]] = []
    cpu = _safe_float(telemetry.get("cpu_percent"))
    mem = _safe_float(telemetry.get("memory_percent"))
    disk = _safe_float(telemetry.get("disk_percent"))
    if cpu >= 85.0:
        alerts.append({
            "level": "danger" if cpu >= 92.0 else "warning",
            "metric": "cpu",
            "message": f"CPU cao ({cpu:.1f}%)",
        })
    if mem >= 85.0:
        alerts.append({
            "level": "danger" if mem >= 92.0 else "warning",
            "metric": "memory",
            "message": f"RAM cao ({mem:.1f}%)",
        })
    if disk >= 90.0:
        alerts.append({
            "level": "danger" if disk >= 95.0 else "warning",
            "metric": "disk",
            "message": f"Ổ đĩa sắp đầy ({disk:.1f}%)",
        })
    return alerts


def get_system_monitor(conn: psycopg.Connection, ctx: Ctx) -> dict[str, Any]:
    """Return Control Plane metrics, workspace agents' telemetry, alerts, and active runtime usage."""
    rbac.require_admin(ctx)
    cp_metrics = collect_host_metrics()
    record_sample("control_plane", cp_metrics, 0)

    worker_rows = conn.execute(
        f"""SELECT w.id, w.host_os, w.arch, w.cpu_count, w.worker_class, w.capacity_slots,
                   w.owner_operator_id, o.name AS owner_name, w.image_digests,
                   w.telemetry, w.telemetry_at, w.last_seen_at,
                   (w.state = 'online' AND w.reconciled_at IS NOT NULL
                    AND w.last_seen_at > now() - interval '{WORKER_FRESH_S} seconds') AS online,
                   (SELECT count(*) FROM runtime r
                    WHERE r.worker_id = w.id AND r.stop_confirmed_at IS NULL) AS active_runtimes
            FROM worker w
            LEFT JOIN operator o ON o.id = w.owner_operator_id
            WHERE o.workspace_id = %(ws)s
               OR (w.owner_operator_id IS NULL AND EXISTS (
                   SELECT 1 FROM worker_credential wc
                   LEFT JOIN operator cb ON cb.id = wc.created_by
                   WHERE wc.worker_id = w.id AND (cb.workspace_id = %(ws)s OR wc.created_by IS NULL)
               ))
            ORDER BY (w.owner_operator_id = %(op)s) DESC NULLS LAST,
                     (w.owner_operator_id IS NULL), o.name NULLS LAST, w.id""",
        {"ws": ctx.workspace_id, "op": ctx.operator_id},
    ).fetchall()

    runtime_rows = conn.execute(
        """SELECT r.id AS runtime_id, r.profile_id, r.worker_id, r.started_at,
                  p.name AS profile_name, p.engine, o.name AS holder_name
           FROM runtime r
           JOIN browser_profile p ON p.id = r.profile_id
           LEFT JOIN operator o ON o.id = r.requested_by
           WHERE r.stop_confirmed_at IS NULL AND p.workspace_id = %s
           ORDER BY r.started_at DESC""",
        (ctx.workspace_id,),
    ).fetchall()

    runtime_usage: dict[str, dict[str, Any]] = {}
    agents: list[dict[str, Any]] = []
    online_cpus: list[float] = []
    online_mems: list[float] = []
    disk_peaks: list[float] = [_safe_float(cp_metrics.get("disk_percent"))]
    total_slots = 0
    total_alerts = 0

    for w in worker_rows:
        raw_tel = w["telemetry"] if isinstance(w["telemetry"], dict) and w["telemetry"] else None
        online = bool(w["online"])
        alerts = _compute_alerts(raw_tel, online)
        cp_alerts = 0
        total_alerts += len(alerts)
        total_slots += int(w["capacity_slots"] or 0)

        if raw_tel:
            for rt in raw_tel.get("runtimes") or []:
                if isinstance(rt, dict) and rt.get("runtime_id"):
                    runtime_usage[str(rt["runtime_id"])] = rt
            if online:
                online_cpus.append(_safe_float(raw_tel.get("cpu_percent")))
                online_mems.append(_safe_float(raw_tel.get("memory_percent")))
                disk_peaks.append(_safe_float(raw_tel.get("disk_percent")))

        agents.append({
            "id": w["id"],
            "host_os": w["host_os"],
            "arch": w["arch"],
            "cpu_count": w["cpu_count"],
            "worker_class": w["worker_class"],
            "capacity_slots": w["capacity_slots"],
            "active_runtimes": int(w["active_runtimes"] or 0),
            "owner": (
                {"id": w["owner_operator_id"], "name": w["owner_name"]}
                if w["owner_operator_id"] is not None
                else None
            ),
            "online": online,
            "engines": sorted((w["image_digests"] or {}).keys()),
            "last_seen_at": w["last_seen_at"],
            "telemetry_at": w["telemetry_at"],
            "telemetry": raw_tel,
            "history": history_for(w["id"]),
            "alerts": alerts,
        })

    cp_alerts = _compute_alerts(cp_metrics, True)
    total_alerts += len(cp_alerts)

    runtimes: list[dict[str, Any]] = []
    for r in runtime_rows:
        usage = runtime_usage.get(str(r["runtime_id"])) or {}
        runtimes.append({
            "runtime_id": r["runtime_id"],
            "profile_id": r["profile_id"],
            "profile_name": r["profile_name"],
            "engine": r["engine"],
            "worker_id": r["worker_id"],
            "holder_name": r["holder_name"],
            "started_at": r["started_at"],
            "pid_count": usage.get("pid_count"),
            "rss_bytes": usage.get("rss_bytes"),
            "cpu_percent": usage.get("cpu_percent"),
        })

    avg_cpu = round(sum(online_cpus) / len(online_cpus), 1) if online_cpus else _safe_float(cp_metrics.get("cpu_percent"))
    avg_mem = round(sum(online_mems) / len(online_mems), 1) if online_mems else _safe_float(cp_metrics.get("memory_percent"))

    return {
        "sampled_at": cp_metrics["sampled_at"],
        "summary": {
            "agents_total": len(agents),
            "agents_online": sum(1 for a in agents if a["online"]),
            "active_runtimes": len(runtimes),
            "capacity_slots": total_slots,
            "avg_cpu_percent": avg_cpu,
            "avg_memory_percent": avg_mem,
            "max_disk_percent": max(disk_peaks) if disk_peaks else 0.0,
            "alerts_count": total_alerts,
        },
        "control_plane": {
            "metrics": cp_metrics,
            "history": history_for("control_plane"),
            "alerts": cp_alerts,
        },
        "agents": agents,
        "runtimes": runtimes,
    }
