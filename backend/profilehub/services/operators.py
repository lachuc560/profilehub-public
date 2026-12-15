"""Operators (staff accounts), groups and permission grants. Admin only."""

from __future__ import annotations

import re
from typing import Any
from uuid import UUID

import psycopg

from ..security import passwords
from . import rbac
from .auth import revoke_operator_access
from .common import Conflict, Ctx, NotFound, ServiceError, audit, delete_secret

_EMAIL = re.compile(r"^[^@\s]{1,64}@[^@\s]{1,190}\.[^@\s]{2,}$")


def public(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": row["id"],
        "email": row["email"],
        "name": row["name"],
        "role": row["role"],
        "mfa_enabled": row["mfa_enabled"],
        "mfa_required": row["mfa_required"],
        "max_runtimes": row["max_runtimes"],
        "disabled": row["disabled_at"] is not None,
        "created_at": row["created_at"],
    }


def list_operators(conn: psycopg.Connection, ctx: Ctx) -> list[dict[str, Any]]:
    rows = conn.execute("SELECT * FROM operator WHERE workspace_id = %s ORDER BY disabled_at NULLS FIRST, lower(name)",
                        (ctx.workspace_id,)).fetchall()
    if not ctx.is_admin:
        # Staff see names only (for the assignee column), nothing else.
        return [{"id": r["id"], "name": r["name"]} for r in rows if r["disabled_at"] is None]
    return [public(r) for r in rows]


def create_operator(conn: psycopg.Connection, ctx: Ctx | None, workspace_id: UUID, email: str, name: str,
                    role: str, password: str, max_runtimes: int = 50) -> dict[str, Any]:
    if ctx is not None:
        rbac.require_admin(ctx)
    email = (email or "").strip()
    if not _EMAIL.match(email):
        raise ServiceError("bad_email", "Email không hợp lệ.")
    if role not in ("admin", "staff"):
        raise ServiceError("bad_role", "Vai trò phải là admin hoặc staff.")
    if not 1 <= int(max_runtimes) <= 200:
        raise ServiceError("bad_max_runtimes", "Giới hạn mở cùng lúc phải từ 1 đến 200.")
    try:
        password_hash = passwords.hash_password(password)
    except passwords.WeakPassword as e:
        raise ServiceError("weak_password", f"Mật khẩu yếu: {e}.") from e
    if conn.execute("SELECT 1 FROM operator WHERE workspace_id = %s AND lower(email) = lower(%s)",
                    (workspace_id, email)).fetchone():
        raise Conflict("email_taken", "Email đã có tài khoản.")
    row = conn.execute(
        """INSERT INTO operator (workspace_id, email, name, role, password_hash, mfa_required, max_runtimes)
           VALUES (%s, %s, %s, %s, %s, %s, %s) RETURNING *""",
        (workspace_id, email, (name or email).strip()[:120], role, password_hash, role == "admin", int(max_runtimes)),
    ).fetchone()
    actor = ctx or Ctx(None, workspace_id, "system", actor_kind="cli")
    audit(conn, actor, "operator.create", target_kind="operator", target_id=row["id"], details={"role": role, "max_runtimes": int(max_runtimes)})
    return public(row)


def set_disabled(conn: psycopg.Connection, ctx: Ctx, operator_id: UUID, disabled: bool) -> dict[str, Any]:
    rbac.require_admin(ctx)
    if operator_id == ctx.operator_id and disabled:
        raise ServiceError("self_disable", "Không tự khóa tài khoản đang dùng.")
    row = conn.execute("UPDATE operator SET disabled_at = CASE WHEN %s THEN now() ELSE NULL END, updated_at = now() "
                       "WHERE id = %s AND workspace_id = %s RETURNING *", (disabled, operator_id, ctx.workspace_id)).fetchone()
    if row is None:
        raise NotFound("operator_not_found", "Không tìm thấy nhân sự.")
    if disabled:
        revoke_operator_access(conn, ctx, operator_id, "disabled")
    audit(conn, ctx, "operator.disable" if disabled else "operator.enable", target_kind="operator", target_id=operator_id)
    return public(row)


def set_role(conn: psycopg.Connection, ctx: Ctx, operator_id: UUID, role: str) -> dict[str, Any]:
    rbac.require_admin(ctx)
    if role not in ("admin", "staff"):
        raise ServiceError("bad_role", "Vai trò phải là admin hoặc staff.")
    if operator_id == ctx.operator_id and role != "admin":
        raise ServiceError("cannot_demote_self", "Không thể tự hạ quyền quản trị viên của chính mình.")
    if role != "admin":
        other_admins = conn.execute(
            "SELECT count(*) AS n FROM operator WHERE workspace_id = %s AND role = 'admin' AND disabled_at IS NULL AND id <> %s",
            (ctx.workspace_id, operator_id),
        ).fetchone()["n"]
        if other_admins == 0:
            raise ServiceError("last_admin", "Không thể hạ quyền quản trị viên hoạt động cuối cùng.")
    row = conn.execute("UPDATE operator SET role = %s, mfa_required = (mfa_required OR %s = 'admin'), updated_at = now() "
                       "WHERE id = %s AND workspace_id = %s RETURNING *",
                       (role, role, operator_id, ctx.workspace_id)).fetchone()
    if row is None:
        raise NotFound("operator_not_found", "Không tìm thấy nhân sự.")
    revoke_operator_access(conn, ctx, operator_id, "role_changed")
    audit(conn, ctx, "operator.set_role", target_kind="operator", target_id=operator_id, details={"role": role})
    return public(row)


def set_max_runtimes(conn: psycopg.Connection, ctx: Ctx, operator_id: UUID, max_runtimes: int) -> dict[str, Any]:
    rbac.require_admin(ctx)
    if not 1 <= int(max_runtimes) <= 200:
        raise ServiceError("bad_max_runtimes", "Giới hạn mở cùng lúc phải từ 1 đến 200.")
    row = conn.execute(
        "UPDATE operator SET max_runtimes = %s, updated_at = now() WHERE id = %s AND workspace_id = %s RETURNING *",
        (int(max_runtimes), operator_id, ctx.workspace_id),
    ).fetchone()
    if row is None:
        raise NotFound("operator_not_found", "Không tìm thấy nhân sự.")
    audit(
        conn,
        ctx,
        "operator.set_max_runtimes",
        target_kind="operator",
        target_id=operator_id,
        details={"max_runtimes": int(max_runtimes)},
    )
    return public(row)


def delete_operator(conn: psycopg.Connection, ctx: Ctx, operator_id: UUID) -> dict[str, Any]:
    """Permanently delete an operator account after safety checks and FK cleanup."""
    rbac.require_admin(ctx)
    if operator_id == ctx.operator_id:
        raise ServiceError("self_delete", "Không thể tự xóa tài khoản đang dùng.")
    row = conn.execute(
        "SELECT * FROM operator WHERE id = %s AND workspace_id = %s FOR UPDATE",
        (operator_id, ctx.workspace_id),
    ).fetchone()
    if row is None:
        raise NotFound("operator_not_found", "Không tìm thấy nhân sự.")
    if row["role"] == "admin" and row["disabled_at"] is None:
        other_admins = conn.execute(
            "SELECT count(*) AS n FROM operator WHERE workspace_id = %s AND role = 'admin' AND disabled_at IS NULL AND id <> %s",
            (ctx.workspace_id, operator_id),
        ).fetchone()["n"]
        if other_admins == 0:
            raise ServiceError("last_admin", "Không thể xóa quản trị viên hoạt động cuối cùng.")

    owned_workers = [
        r["id"]
        for r in conn.execute(
            "SELECT id FROM worker WHERE owner_operator_id = %s FOR UPDATE",
            (operator_id,),
        ).fetchall()
    ]
    has_active_runtime = conn.execute(
        """SELECT 1 FROM runtime
           WHERE stop_confirmed_at IS NULL
             AND (requested_by = %s OR worker_id = ANY(%s::text[]))
           LIMIT 1""",
        (operator_id, owned_workers),
    ).fetchone()
    has_active_lease = conn.execute(
        """SELECT 1 FROM profile_lease
           WHERE (control_holder_id = %s AND state <> 'expired')
              OR (worker_id = ANY(%s::text[]) AND state <> 'expired')
           LIMIT 1""",
        (operator_id, owned_workers),
    ).fetchone()
    if has_active_runtime or has_active_lease:
        raise Conflict(
            "operator_has_active_runtime",
            "Nhân sự đang có phiên trình duyệt hoạt động. Hãy đóng các profile đang mở trước khi xóa tài khoản.",
            action="close_first",
        )

    conn.execute(
        """UPDATE worker_credential
           SET revoked_at = COALESCE(revoked_at, now()),
               owner_operator_id = CASE WHEN owner_operator_id = %s THEN NULL ELSE owner_operator_id END
           WHERE owner_operator_id = %s OR worker_id = ANY(%s::text[])""",
        (operator_id, operator_id, owned_workers),
    )
    conn.execute("UPDATE worker_credential SET created_by = NULL WHERE created_by = %s", (operator_id,))

    fallback_owner_id = ctx.operator_id
    if fallback_owner_id is None and owned_workers:
        fb_row = conn.execute(
            """SELECT id FROM operator
               WHERE workspace_id = %s AND role = 'admin' AND disabled_at IS NULL AND id <> %s
               ORDER BY created_at LIMIT 1""",
            (ctx.workspace_id, operator_id),
        ).fetchone()
        fallback_owner_id = fb_row["id"] if fb_row else None

    removed_workers: list[str] = []
    reassigned_workers: list[str] = []
    for wid in owned_workers:
        in_use = conn.execute(
            """SELECT 1 WHERE EXISTS (SELECT 1 FROM browser_profile WHERE home_worker_id = %s)
                         OR EXISTS (SELECT 1 FROM runtime WHERE worker_id = %s)
                         OR EXISTS (SELECT 1 FROM profile_lease WHERE worker_id = %s)""",
            (wid, wid, wid),
        ).fetchone()
        if in_use:
            conn.execute(
                "UPDATE worker SET owner_operator_id = %s, state = 'draining' WHERE id = %s",
                (fallback_owner_id, wid),
            )
            reassigned_workers.append(wid)
        else:
            conn.execute("DELETE FROM worker_command WHERE worker_id = %s", (wid,))
            conn.execute("UPDATE runtime_request SET worker_id = NULL WHERE worker_id = %s", (wid,))
            conn.execute("DELETE FROM worker WHERE id = %s", (wid,))
            removed_workers.append(wid)

    conn.execute("DELETE FROM operator_session WHERE operator_id = %s", (operator_id,))
    conn.execute("DELETE FROM permission_grant WHERE operator_id = %s", (operator_id,))
    conn.execute("DELETE FROM runtime_request WHERE operator_id = %s", (operator_id,))

    unassigned_profiles = conn.execute(
        "UPDATE browser_profile SET assignee_id = NULL, updated_at = now() WHERE assignee_id = %s",
        (operator_id,),
    ).rowcount
    conn.execute("UPDATE browser_profile SET created_by = NULL WHERE created_by = %s", (operator_id,))
    conn.execute("UPDATE browser_profile SET deleted_by = NULL WHERE deleted_by = %s", (operator_id,))
    conn.execute("UPDATE permission_grant SET created_by = NULL WHERE created_by = %s", (operator_id,))
    conn.execute("UPDATE proxy SET created_by = NULL WHERE created_by = %s", (operator_id,))
    conn.execute("UPDATE proxy_check SET checked_by = NULL WHERE checked_by = %s", (operator_id,))
    conn.execute("UPDATE identity_version SET created_by = NULL WHERE created_by = %s", (operator_id,))
    conn.execute("UPDATE account_ref SET created_by = NULL WHERE created_by = %s", (operator_id,))
    conn.execute("UPDATE account_credential SET updated_by = NULL WHERE updated_by = %s", (operator_id,))
    conn.execute("UPDATE login_status SET set_by = NULL WHERE set_by = %s", (operator_id,))
    conn.execute(
        "UPDATE profile_lease SET control_holder_id = NULL, control_state = 'unassigned' WHERE control_holder_id = %s",
        (operator_id,),
    )
    conn.execute("UPDATE runtime SET requested_by = NULL WHERE requested_by = %s", (operator_id,))
    conn.execute("UPDATE cookie_import SET created_by = NULL WHERE created_by = %s", (operator_id,))

    totp_secret_id = row["totp_secret_id"]
    conn.execute("DELETE FROM operator WHERE id = %s AND workspace_id = %s", (operator_id, ctx.workspace_id))
    if totp_secret_id is not None:
        delete_secret(conn, totp_secret_id)

    audit(
        conn,
        ctx,
        "operator.delete",
        target_kind="operator",
        target_id=operator_id,
        details={
            "email": row["email"],
            "name": row["name"],
            "role": row["role"],
            "unassigned_profiles": unassigned_profiles,
            "removed_workers": removed_workers,
            "reassigned_workers": reassigned_workers,
        },
    )
    return {"ok": True, "unassigned_profiles": unassigned_profiles}


# --- groups -----------------------------------------------------------------


def list_groups(conn: psycopg.Connection, ctx: Ctx) -> list[dict[str, Any]]:
    rows = conn.execute(
        """SELECT g.id, g.name, count(p.id) FILTER (WHERE p.deleted_at IS NULL) AS profiles
           FROM profile_group g LEFT JOIN browser_profile p ON p.group_id = g.id
           WHERE g.workspace_id = %s GROUP BY g.id ORDER BY lower(g.name)""", (ctx.workspace_id,)).fetchall()
    return [dict(r) for r in rows]


def create_group(conn: psycopg.Connection, ctx: Ctx, name: str) -> dict[str, Any]:
    name = (name or "").strip()
    if not 1 <= len(name) <= 80:
        raise ServiceError("bad_name", "Tên nhóm cần 1–80 ký tự.")
    if conn.execute("SELECT 1 FROM profile_group WHERE workspace_id = %s AND lower(name) = lower(%s)",
                    (ctx.workspace_id, name)).fetchone():
        raise Conflict("name_taken", "Tên nhóm đã tồn tại.")
    row = conn.execute("INSERT INTO profile_group (workspace_id, name, created_by) VALUES (%s, %s, %s) RETURNING id, name",
                       (ctx.workspace_id, name, ctx.operator_id)).fetchone()
    audit(conn, ctx, "group.create", target_kind="group", target_id=row["id"])
    return {**row, "profiles": 0}


def rename_group(conn: psycopg.Connection, ctx: Ctx, group_id: UUID, name: str) -> dict[str, Any]:
    name = (name or "").strip()
    if not 1 <= len(name) <= 80:
        raise ServiceError("bad_name", "Tên nhóm cần 1–80 ký tự.")
    row = conn.execute(
        "SELECT id, name, created_by FROM profile_group WHERE id = %s AND workspace_id = %s FOR UPDATE",
        (group_id, ctx.workspace_id),
    ).fetchone()
    if row is None:
        raise NotFound("group_not_found", "Không tìm thấy thư mục.")
    if not ctx.is_admin and (
        row["created_by"] != ctx.operator_id
        or conn.execute(
            """SELECT 1 FROM browser_profile WHERE group_id = %s AND deleted_at IS NULL
               AND NOT (created_by = %s AND assignee_id = %s) LIMIT 1""",
            (group_id, ctx.operator_id, ctx.operator_id),
        ).fetchone()
    ):
        rbac.require_admin(ctx)
    if conn.execute(
        "SELECT 1 FROM profile_group WHERE workspace_id = %s AND lower(name) = lower(%s) AND id <> %s",
        (ctx.workspace_id, name, group_id),
    ).fetchone():
        raise Conflict("name_taken", "Tên nhóm đã tồn tại.")
    conn.execute("UPDATE profile_group SET name = %s WHERE id = %s", (name, group_id))
    count = conn.execute(
        "SELECT count(*) AS n FROM browser_profile WHERE group_id = %s AND deleted_at IS NULL",
        (group_id,),
    ).fetchone()["n"]
    audit(conn, ctx, "group.rename", target_kind="group", target_id=group_id,
          details={"before": row["name"], "after": name})
    return {"id": group_id, "name": name, "profiles": count}


def delete_group(conn: psycopg.Connection, ctx: Ctx, group_id: UUID) -> dict[str, Any]:
    """Delete a folder without deleting its profiles (they become ungrouped)."""
    row = conn.execute(
        "SELECT id, name, created_by FROM profile_group WHERE id = %s AND workspace_id = %s FOR UPDATE",
        (group_id, ctx.workspace_id),
    ).fetchone()
    if row is None:
        raise NotFound("group_not_found", "Không tìm thấy thư mục.")
    if not ctx.is_admin and (
        row["created_by"] != ctx.operator_id
        or conn.execute(
            """SELECT 1 FROM browser_profile WHERE group_id = %s AND deleted_at IS NULL
               AND NOT (created_by = %s AND assignee_id = %s) LIMIT 1""",
            (group_id, ctx.operator_id, ctx.operator_id),
        ).fetchone()
    ):
        rbac.require_admin(ctx)
    moved = conn.execute(
        "UPDATE browser_profile SET group_id = NULL, updated_at = now() WHERE group_id = %s AND workspace_id = %s",
        (group_id, ctx.workspace_id),
    ).rowcount
    grant_ops = conn.execute(
        "DELETE FROM permission_grant WHERE workspace_id = %s AND target_kind = 'group' AND target_id = %s "
        "RETURNING operator_id",
        (ctx.workspace_id, group_id),
    ).fetchall()
    for op_id in {r["operator_id"] for r in grant_ops}:
        revoke_operator_access(conn, ctx, op_id, "group_deleted")
    conn.execute("DELETE FROM profile_group WHERE id = %s AND workspace_id = %s", (group_id, ctx.workspace_id))
    audit(conn, ctx, "group.delete", target_kind="group", target_id=group_id,
          details={"name": row["name"], "moved_profiles": moved, "removed_grants": len(grant_ops)})
    return {"ok": True, "moved_profiles": moved}


# --- grants -----------------------------------------------------------------

GRANT_FLAGS = ("can_run", "can_view_credentials", "can_edit_config", "can_export_session")


def list_grants(conn: psycopg.Connection, ctx: Ctx, operator_id: UUID) -> list[dict[str, Any]]:
    rbac.require_admin(ctx)
    if not conn.execute("SELECT 1 FROM operator WHERE id = %s AND workspace_id = %s",
                        (operator_id, ctx.workspace_id)).fetchone():
        raise NotFound("operator_not_found", "Không tìm thấy nhân sự.")
    rows = conn.execute(
        """SELECT g.*, coalesce(pg.name, bp.name) AS target_name FROM permission_grant g
           LEFT JOIN profile_group pg ON g.target_kind = 'group' AND pg.id = g.target_id
           LEFT JOIN browser_profile bp ON g.target_kind = 'profile' AND bp.id = g.target_id
           WHERE g.operator_id = %s AND g.workspace_id = %s ORDER BY g.target_kind, target_name""",
        (operator_id, ctx.workspace_id),
    ).fetchall()
    return [{k: r[k] for k in ("id", "target_kind", "target_id", "target_name", *GRANT_FLAGS)} for r in rows]


def upsert_grant(conn: psycopg.Connection, ctx: Ctx, operator_id: UUID, data: dict[str, Any]) -> dict[str, Any]:
    rbac.require_admin(ctx)
    if not conn.execute("SELECT 1 FROM operator WHERE id = %s AND workspace_id = %s",
                        (operator_id, ctx.workspace_id)).fetchone():
        raise NotFound("operator_not_found", "Không tìm thấy nhân sự.")
    kind = data.get("target_kind")
    if kind not in ("group", "profile"):
        raise ServiceError("bad_target", "Quyền gán theo nhóm hoặc theo profile.")
    table = "profile_group" if kind == "group" else "browser_profile"
    if not conn.execute(f"SELECT 1 FROM {table} WHERE id = %s AND workspace_id = %s",
                        (data.get("target_id"), ctx.workspace_id)).fetchone():
        raise NotFound("target_not_found", "Không tìm thấy nhóm/profile.")
    flags = {f: bool(data.get(f)) for f in GRANT_FLAGS}
    row = conn.execute(
        f"""INSERT INTO permission_grant (workspace_id, operator_id, target_kind, target_id, {", ".join(GRANT_FLAGS)}, created_by)
            VALUES (%s, %s, %s, %s, {", ".join(["%s"] * len(GRANT_FLAGS))}, %s)
            ON CONFLICT (operator_id, target_kind, target_id)
            DO UPDATE SET {", ".join(f"{f} = EXCLUDED.{f}" for f in GRANT_FLAGS)}
            RETURNING *""",
        (ctx.workspace_id, operator_id, kind, data["target_id"], *flags.values(), ctx.operator_id),
    ).fetchone()
    # Narrowing access must end the operator's current sessions (auth_epoch).
    revoke_operator_access(conn, ctx, operator_id, "grant_changed")
    audit(conn, ctx, "grant.upsert", target_kind="operator", target_id=operator_id,
          details={"target_kind": kind, "target_id": str(data["target_id"]), **flags})
    return {k: row[k] for k in ("id", "target_kind", "target_id", *GRANT_FLAGS)}


def delete_grant(conn: psycopg.Connection, ctx: Ctx, grant_id: UUID) -> None:
    rbac.require_admin(ctx)
    row = conn.execute("DELETE FROM permission_grant WHERE id = %s AND workspace_id = %s RETURNING operator_id",
                       (grant_id, ctx.workspace_id)).fetchone()
    if row is None:
        raise NotFound("grant_not_found", "Không tìm thấy quyền.")
    revoke_operator_access(conn, ctx, row["operator_id"], "grant_removed")
    audit(conn, ctx, "grant.delete", target_kind="operator", target_id=row["operator_id"],
          details={"grant_id": str(grant_id)})
