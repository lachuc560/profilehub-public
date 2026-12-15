from __future__ import annotations

from uuid import UUID

import pytest

from profilehub import db
from profilehub.config import load_settings
from profilehub.services import machines, monitor
from profilehub.services.common import Ctx


def test_collect_host_metrics_returns_cpu_ram_disk() -> None:
    metrics = monitor.collect_host_metrics()
    assert metrics["cpu_count_logical"] >= 1
    assert 0.0 <= metrics["cpu_percent"] <= 100.0
    assert metrics["memory_total_bytes"] > 0
    assert 0.0 <= metrics["memory_percent"] <= 100.0
    assert metrics["disk_total_bytes"] > 0
    assert 0.0 <= metrics["disk_percent"] <= 100.0
    assert metrics["sampled_at"]


def test_save_telemetry_and_get_system_monitor() -> None:
    settings = load_settings()
    db.init_pool(settings.database_url)
    ctx = Ctx(
        operator_id=UUID("7be2962b-9bf8-4339-a4f9-b854987820b8"),
        workspace_id=UUID("7fcb9259-5b99-4c9c-ab30-3e8e5ee21654"),
        role="admin",
        name="Sabo",
    )
    worker_id = "__test_monitor_worker__"
    with pytest.raises(RuntimeError, match="rollback_monitor_tx"), db.tx() as conn:
        conn.execute(
            """INSERT INTO worker (id, worker_class, arch, host_os, owner_operator_id, state,
                                   boot_id, reconciled_at, last_seen_at, capacity_slots)
               VALUES (%s, 'desktop', 'amd64', 'windows', %s, 'online',
                       'boot-test', now(), now(), 4)""",
            (worker_id, ctx.operator_id),
        )
        sample = {
            "sampled_at": "2026-12-05T05:00:00+00:00",
            "hostname": "SABO-PC",
            "cpu_percent": 93.5,
            "cpu_count_logical": 16,
            "memory_total_bytes": 16 * 1024**3,
            "memory_used_bytes": 14 * 1024**3,
            "memory_available_bytes": 2 * 1024**3,
            "memory_percent": 87.5,
            "disk_path": "C:\\",
            "disk_total_bytes": 500 * 1024**3,
            "disk_used_bytes": 460 * 1024**3,
            "disk_free_bytes": 40 * 1024**3,
            "disk_percent": 92.0,
            "runtimes": [],
        }
        monitor.save_worker_telemetry(conn, worker_id, sample)

        m_list = machines.list_machines(conn, ctx)["machines"]
        found_machine = next(m for m in m_list if m["id"] == worker_id)
        assert found_machine["telemetry"]["cpu_percent"] == 93.5
        assert found_machine["telemetry_at"] is not None

        mon = monitor.get_system_monitor(conn, ctx)
        assert mon["control_plane"]["metrics"]["memory_total_bytes"] > 0
        agent = next(a for a in mon["agents"] if a["id"] == worker_id)
        assert agent["online"] is True
        assert {al["metric"] for al in agent["alerts"]} == {"cpu", "memory", "disk"}
        assert len(agent["history"]) >= 1
        assert mon["summary"]["alerts_count"] >= 3

        raise RuntimeError("rollback_monitor_tx")
