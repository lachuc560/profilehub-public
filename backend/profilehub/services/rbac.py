"""Role and per-profile permissions (TEAM_APP_SPEC §3).

Admins can do everything. Staff see a profile when it is assigned to them or
when a grant covers the profile or its group; what they may do with it comes
from the union of the grants that cover it.
"""

from __future__ import annotations

from dataclasses import dataclass
from uuid import UUID

import psycopg

from .common import Ctx, Forbidden, NotFound

PERMS = ("can_view", "can_run", "can_view_credentials", "can_edit_config", "can_export_session")


@dataclass(frozen=True)
class Effective:
    can_view: bool = False
    can_run: bool = False
    can_view_credentials: bool = False
    can_edit_config: bool = False
    can_export_session: bool = False

    def as_dict(self) -> dict[str, bool]:
        return {p: getattr(self, p) for p in PERMS}


ADMIN = Effective(True, True, True, True, True)

# SQL predicate: rows of browser_profile p visible to operator %(op)s.
VISIBLE_SQL = """(
    p.assignee_id = %(op)s
    OR EXISTS (SELECT 1 FROM worker hw WHERE hw.id = p.home_worker_id AND hw.owner_operator_id = %(op)s)
    OR EXISTS (SELECT 1 FROM permission_grant g
               WHERE g.operator_id = %(op)s
                 AND ((g.target_kind = 'profile' AND g.target_id = p.id)
                   OR (g.target_kind = 'group' AND g.target_id = p.group_id)))
)"""


def require_admin(ctx: Ctx) -> None:
    if not ctx.is_admin:
        raise Forbidden("admin_only", "Chỉ quản trị viên được làm thao tác này.", action="contact_admin")


def is_self_owned(conn: psycopg.Connection, ctx: Ctx, profile_id: UUID) -> bool:
    if ctx.is_admin or ctx.operator_id is None:
        return False
    row = conn.execute(
        "SELECT created_by, assignee_id FROM browser_profile WHERE id = %s AND workspace_id = %s",
        (profile_id, ctx.workspace_id),
    ).fetchone()
    return row is not None and row["created_by"] == ctx.operator_id and row["assignee_id"] == ctx.operator_id


def require_admin_or_self_owned(conn: psycopg.Connection, ctx: Ctx, profile_id: UUID) -> None:
    if ctx.is_admin:
        return
    if not is_self_owned(conn, ctx, profile_id):
        raise Forbidden("admin_only", "Chỉ quản trị viên được làm thao tác này.", action="contact_admin")


def effective(conn: psycopg.Connection, ctx: Ctx, profile_id: UUID) -> Effective:
    row = conn.execute(
        """SELECT p.id, p.group_id, p.assignee_id, p.created_by, w.owner_operator_id AS home_owner_id FROM browser_profile p
           LEFT JOIN worker w ON w.id = p.home_worker_id WHERE p.id = %s AND p.workspace_id = %s""",
        (profile_id, ctx.workspace_id),
    ).fetchone()
    if row is None:
        raise NotFound("profile_not_found", "Không tìm thấy profile.")
    if ctx.is_admin:
        return ADMIN
    if row["created_by"] == ctx.operator_id and row["assignee_id"] == ctx.operator_id:
        return ADMIN
    grants = conn.execute(
        """SELECT bool_or(can_run) AS can_run, bool_or(can_view_credentials) AS can_view_credentials,
                  bool_or(can_edit_config) AS can_edit_config, bool_or(can_export_session) AS can_export_session,
                  count(*) AS n
           FROM permission_grant
           WHERE operator_id = %s AND ((target_kind = 'profile' AND target_id = %s)
                                       OR (target_kind = 'group' AND target_id = %s))""",
        (ctx.operator_id, profile_id, row["group_id"]),
    ).fetchone()
    # ADR-006: the person whose machine holds a desktop profile is the one who
    # can open it there, so they see and run it like its assignee.
    assigned = row["assignee_id"] == ctx.operator_id or row["home_owner_id"] == ctx.operator_id
    if not assigned and not grants["n"]:
        # Same answer as a missing profile: staff cannot probe for ids.
        raise NotFound("profile_not_found", "Không tìm thấy profile.")
    return Effective(
        can_view=True,
        # The assignee (or the home machine's owner) works the profile day to day, so may open it.
        can_run=assigned or bool(grants["can_run"]),
        can_view_credentials=bool(grants["can_view_credentials"]),
        can_edit_config=bool(grants["can_edit_config"]),
        can_export_session=bool(grants["can_export_session"]),
    )


def require(conn: psycopg.Connection, ctx: Ctx, profile_id: UUID, perm: str) -> Effective:
    eff = effective(conn, ctx, profile_id)
    if not getattr(eff, perm):
        raise Forbidden("permission_denied", "Bạn không có quyền này trên profile.", action="contact_admin",
                        permission=perm)
    return eff
