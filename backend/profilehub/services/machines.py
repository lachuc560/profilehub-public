"""Desktop and server worker listing and token management (admin UI)."""

from __future__ import annotations

import re
from typing import Any
from uuid import UUID

import psycopg

from ..coordinator import worker_ops
from ..coordinator.placement import WORKER_FRESH_S
from . import rbac
from .common import Ctx, Forbidden, NotFound, ServiceError, audit

_WORKER_ID_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9._-]{1,63}$")


def list_machines(conn: psycopg.Connection, ctx: Ctx) -> dict[str, Any]:
    """Desktop machines (and server workers + issued tokens for admins)."""
    if ctx.is_admin:
        rows = conn.execute(
            f"""SELECT w.id, w.host_os, w.arch, w.cpu_count, w.worker_class, w.capacity_slots,
                       w.owner_operator_id, o.name AS owner_name, w.image_digests,
                       (w.image_digests ? 'fingerprint_chromium' OR w.image_digests ? 'shardx_chromium' OR w.image_digests ? 'aliasmode_chromium' OR w.image_digests ? 'aliasmode_firefox' OR w.image_digests ? 'chromaphore_chromium')
                           AS has_engine,
                       w.image_digests ? 'shardx_chromium' AS has_shardx,
                       (w.state = 'online' AND w.reconciled_at IS NOT NULL
                        AND w.last_seen_at > now() - interval '{WORKER_FRESH_S} seconds') AS online,
                       w.last_seen_at, w.telemetry, w.telemetry_at,
                       (SELECT count(*) FROM browser_profile p
                        WHERE p.home_worker_id = w.id AND p.deleted_at IS NULL) AS profiles,
                       (SELECT count(*) FROM runtime r
                        WHERE r.worker_id = w.id AND r.stop_confirmed_at IS NULL) AS active_runtimes,
                       (SELECT count(*) FROM worker_credential wc
                        WHERE wc.worker_id = w.id AND wc.revoked_at IS NULL) AS live_tokens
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
    else:
        rows = conn.execute(
            f"""SELECT w.id, w.host_os, w.arch, w.cpu_count, w.worker_class, w.capacity_slots,
                       w.owner_operator_id, o.name AS owner_name, w.image_digests,
                       (w.image_digests ? 'fingerprint_chromium' OR w.image_digests ? 'shardx_chromium' OR w.image_digests ? 'aliasmode_chromium' OR w.image_digests ? 'aliasmode_firefox' OR w.image_digests ? 'chromaphore_chromium')
                           AS has_engine,
                       w.image_digests ? 'shardx_chromium' AS has_shardx,
                       (w.state = 'online' AND w.reconciled_at IS NOT NULL
                        AND w.last_seen_at > now() - interval '{WORKER_FRESH_S} seconds') AS online,
                       w.last_seen_at, w.telemetry, w.telemetry_at,
                       (SELECT count(*) FROM browser_profile p
                        WHERE p.home_worker_id = w.id AND p.deleted_at IS NULL) AS profiles,
                       (SELECT count(*) FROM runtime r
                        WHERE r.worker_id = w.id AND r.stop_confirmed_at IS NULL) AS active_runtimes,
                       (SELECT count(*) FROM worker_credential wc
                        WHERE wc.worker_id = w.id AND wc.revoked_at IS NULL) AS live_tokens
                FROM worker w
                JOIN operator o ON o.id = w.owner_operator_id
                WHERE o.workspace_id = %(ws)s AND w.owner_operator_id = %(op)s
                ORDER BY online DESC, w.id""",
            {"ws": ctx.workspace_id, "op": ctx.operator_id},
        ).fetchall()

    machines = [
        {
            "id": r["id"],
            "host_os": r["host_os"],
            "arch": r["arch"],
            "cpu_count": r["cpu_count"],
            "worker_class": r["worker_class"],
            "capacity_slots": r["capacity_slots"],
            "owner": (
                {"id": r["owner_operator_id"], "name": r["owner_name"]}
                if r["owner_operator_id"] is not None
                else None
            ),
            "mine": r["owner_operator_id"] == ctx.operator_id,
            "shared": False,
            "online": r["online"],
            "has_engine": r["has_engine"],
            "has_shardx": r["has_shardx"],
            "engines": sorted((r["image_digests"] or {}).keys()),
            "last_seen_at": r["last_seen_at"],
            "telemetry": (r["telemetry"] if isinstance(r["telemetry"], dict) and r["telemetry"] else None),
            "telemetry_at": r["telemetry_at"],
            "profiles": r["profiles"],
            "active_runtimes": r["active_runtimes"],
            "live_tokens": r["live_tokens"],
        }
        for r in rows
    ]

    if not ctx.is_admin:
        return {"machines": machines}

    cred_rows = conn.execute(
        """SELECT wc.id, wc.worker_id, wc.owner_operator_id, o.name AS owner_name,
                  cb.name AS created_by_name, wc.created_at, wc.revoked_at
           FROM worker_credential wc
           LEFT JOIN operator o ON o.id = wc.owner_operator_id
           LEFT JOIN operator cb ON cb.id = wc.created_by
           WHERE o.workspace_id = %(ws)s
              OR (wc.owner_operator_id IS NULL AND (cb.workspace_id = %(ws)s OR wc.created_by IS NULL))
           ORDER BY (wc.revoked_at IS NULL) DESC, wc.created_at DESC
           LIMIT 200""",
        {"ws": ctx.workspace_id},
    ).fetchall()
    credentials = [
        {
            "id": r["id"],
            "worker_id": r["worker_id"],
            "owner": (
                {"id": r["owner_operator_id"], "name": r["owner_name"]}
                if r["owner_operator_id"] is not None
                else None
            ),
            "created_by_name": r["created_by_name"],
            "created_at": r["created_at"],
            "revoked_at": r["revoked_at"],
            "active": r["revoked_at"] is None,
        }
        for r in cred_rows
    ]
    return {"machines": machines, "credentials": credentials}


def create_worker_token(
    conn: psycopg.Connection,
    ctx: Ctx,
    worker_id: str,
    owner_operator_id: UUID | None = None,
) -> dict[str, Any]:
    """Issue a one-time worker credential token; never store or audit the plaintext."""
    rbac.require_admin(ctx)
    worker_id = (worker_id or "").strip()
    if not _WORKER_ID_RE.match(worker_id):
        raise ServiceError(
            "bad_worker_id",
            "Mã máy gồm 2–64 ký tự (chữ, số, dấu chấm, gạch ngang, gạch dưới).",
        )
    if owner_operator_id is not None:
        op = conn.execute(
            "SELECT id, name FROM operator WHERE id = %s AND workspace_id = %s AND disabled_at IS NULL",
            (owner_operator_id, ctx.workspace_id),
        ).fetchone()
        if op is None:
            raise NotFound("operator_not_found", "Không tìm thấy nhân sự hoặc tài khoản đã bị khóa.")
    token = worker_ops.create_credential(
        conn, worker_id, created_by=ctx.operator_id, owner_operator_id=owner_operator_id
    )
    audit(
        conn,
        ctx,
        "machine.token_create",
        target_kind="machine",
        details={
            "worker_id": worker_id,
            "owner_operator_id": str(owner_operator_id) if owner_operator_id else None,
        },
    )
    return {
        "worker_id": worker_id,
        "token": token,
        "owner_operator_id": str(owner_operator_id) if owner_operator_id else None,
    }


def revoke_worker_tokens(conn: psycopg.Connection, ctx: Ctx, worker_id: str) -> dict[str, Any]:
    """Revoke all active credentials for a worker in this workspace."""
    rbac.require_admin(ctx)
    worker_id = (worker_id or "").strip()
    known = conn.execute(
        """SELECT 1 FROM worker w
           LEFT JOIN operator o ON o.id = w.owner_operator_id
           WHERE w.id = %(wid)s
             AND (o.workspace_id = %(ws)s OR (w.owner_operator_id IS NULL AND EXISTS (
                 SELECT 1 FROM worker_credential wc LEFT JOIN operator cb ON cb.id = wc.created_by
                 WHERE wc.worker_id = w.id AND (cb.workspace_id = %(ws)s OR wc.created_by IS NULL)
             )))
           UNION ALL
           SELECT 1 FROM worker_credential wc
           LEFT JOIN operator o ON o.id = wc.owner_operator_id
           LEFT JOIN operator cb ON cb.id = wc.created_by
           WHERE wc.worker_id = %(wid)s
             AND (o.workspace_id = %(ws)s OR (wc.owner_operator_id IS NULL AND (cb.workspace_id = %(ws)s OR wc.created_by IS NULL)))
           LIMIT 1""",
        {"wid": worker_id, "ws": ctx.workspace_id},
    ).fetchone()
    if known is None:
        raise NotFound("machine_not_found", "Không tìm thấy máy chạy này.")
    revoked = worker_ops.revoke_credentials(conn, worker_id)
    audit(
        conn,
        ctx,
        "machine.token_revoke",
        target_kind="machine",
        details={"worker_id": worker_id, "revoked": revoked},
    )
    return {"ok": True, "worker_id": worker_id, "revoked": revoked}


_HOST_SAFE_RE = re.compile(r"[^a-z0-9-]+")


def _derive_self_worker_id(ctx: Ctx, hostname: str) -> str:
    """Deterministic per-operator, per-host desktop worker_id within _WORKER_ID_RE."""
    raw = (hostname or "pc").strip().lower().replace("_", "-").replace(".", "-")
    slug = _HOST_SAFE_RE.sub("-", raw).strip("-")[:24] or "pc"
    op_tag = str(ctx.operator_id).replace("-", "")[:8]
    candidate = f"pc-{slug}-{op_tag}"[:64]
    if not _WORKER_ID_RE.match(candidate):
        candidate = f"pc-{op_tag}"
    return candidate


def pair_self(
    conn: psycopg.Connection,
    ctx: Ctx,
    *,
    hostname: str,
    arch: str = "",
    os_name: str = "",
    rotate: bool = True,
    worker_api_url: str = "http://127.0.0.1:18081",
) -> dict[str, Any]:
    """Self-pair the caller's desktop machine to their own operator account.

    Any authenticated operator (admin or staff) may register their own desktop
    agent without admin intervention. Each (hostname, operator_id) pair gets a
    distinct worker_id so multiple staff sharing a host stay isolated.
    """
    worker_id = _derive_self_worker_id(ctx, hostname)
    row = conn.execute(
        "SELECT owner_operator_id FROM worker WHERE id = %(wid)s",
        {"wid": worker_id},
    ).fetchone()
    owner_id = row["owner_operator_id"] if isinstance(row, dict) else (row[0] if row is not None else None)
    if owner_id is not None and owner_id != ctx.operator_id:
        raise Forbidden("worker_owned_by_other", "Mã máy chạy này thuộc về tài khoản khác.")
    if rotate:
        worker_ops.revoke_credentials(conn, worker_id)
    token = worker_ops.create_credential(
        conn,
        worker_id,
        created_by=ctx.operator_id,
        owner_operator_id=ctx.operator_id,
    )
    audit(
        conn,
        ctx,
        "machine.pair_self",
        target_kind="machine",
        details={
            "worker_id": worker_id,
            "hostname": (hostname or "")[:64],
            "os": (os_name or "")[:32],
            "arch": (arch or "")[:32],
        },
    )
    return {
        "worker_id": worker_id,
        "token": token,
        "owner_operator_id": str(ctx.operator_id),
        "worker_api_url": worker_api_url,
    }
