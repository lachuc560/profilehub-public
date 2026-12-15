"""Vault (IMPLEMENTATION_PLAN §4.1).

The generic secret API never returns plaintext. Plaintext leaves the server
only through two business endpoints, each needing: a live session at the
current auth_epoch with MFA passed, MFA enrolled on the account, the
`can_view_credentials` permission on *that* profile, a rate limit, no-store
caching, and an audit entry that never contains the value.

- reveal password: the operator may keep what they saw; revoking access later
  cannot take it back (the UI says so).
- current TOTP code: only the current code and its remaining seconds, never the seed.
- inject into a remote session needs a runtime with control (M3): not here.
"""

from __future__ import annotations

import math
import re
import threading
import time
from typing import Any
from uuid import UUID

import psycopg
import pyotp

from . import rbac
from .common import (
    Conflict,
    Ctx,
    Forbidden,
    NotFound,
    ServiceError,
    audit,
    audit_detached,
    delete_secret,
    read_secret,
    store_secret,
)

_PLATFORM = re.compile(r"^[a-z0-9][a-z0-9_.-]{0,39}$")
LOGIN_STATES = ("not_logged_in", "logged_in_by_operator", "needs_relogin", "locked_or_restricted")


class _Budget:
    """Plaintext reads per operator per hour (in-process; one control plane)."""

    def __init__(self, limit: int = 30, window_s: float = 3600) -> None:
        self.limit, self.window = limit, window_s
        self._hits: dict[UUID, list[float]] = {}
        self._lock = threading.Lock()

    def take(self, operator_id: UUID) -> bool:
        now = time.monotonic()
        with self._lock:
            hits = [t for t in self._hits.get(operator_id, []) if now - t < self.window]
            if len(hits) >= self.limit:
                self._hits[operator_id] = hits
                return False
            hits.append(now)
            self._hits[operator_id] = hits
            return True


budget = _Budget()


def _account(conn: psycopg.Connection, ctx: Ctx, account_id: UUID, lock: bool = False) -> dict[str, Any]:
    row = conn.execute(
        "SELECT a.*, c.login_id, c.password_secret_id, c.totp_secret_id, c.recovery_secret_id, c.updated_at AS cred_updated_at "
        "FROM account_ref a LEFT JOIN account_credential c ON c.account_ref_id = a.id "
        "WHERE a.id = %s AND a.workspace_id = %s AND a.unbound_at IS NULL" + (" FOR UPDATE OF a" if lock else ""),
        (account_id, ctx.workspace_id),
    ).fetchone()
    if row is None:
        raise NotFound("account_not_found", "Không tìm thấy tài khoản.")
    return row


def public(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": row["id"],
        "profile_id": row["profile_id"],
        "platform": row["platform"],
        "handle": row["handle"],
        "display_label": row["display_label"],
        "login_id": row.get("login_id") or "",
        "has_password": row.get("password_secret_id") is not None,
        "has_totp": row.get("totp_secret_id") is not None,
        "has_recovery": row.get("recovery_secret_id") is not None,
        "credentials_updated_at": row.get("cred_updated_at"),
        "created_at": row["created_at"],
    }


def _require_manage(conn: psycopg.Connection, ctx: Ctx, profile_id: UUID) -> None:
    eff = rbac.effective(conn, ctx, profile_id)
    if not (ctx.is_admin or (eff.can_edit_config and eff.can_view_credentials)):
        raise Forbidden("permission_denied", "Bạn không có quyền quản lý tài khoản của profile này.",
                        action="contact_admin")


def list_accounts(conn: psycopg.Connection, ctx: Ctx, profile_id: UUID) -> list[dict[str, Any]]:
    rbac.effective(conn, ctx, profile_id)
    rows = conn.execute(
        "SELECT a.*, c.login_id, c.password_secret_id, c.totp_secret_id, c.recovery_secret_id, c.updated_at AS cred_updated_at "
        "FROM account_ref a LEFT JOIN account_credential c ON c.account_ref_id = a.id "
        "WHERE a.profile_id = %s AND a.unbound_at IS NULL ORDER BY a.platform", (profile_id,)).fetchall()
    statuses = {r["platform"]: r for r in conn.execute(
        "SELECT ls.*, o.name AS set_by_name FROM login_status ls LEFT JOIN operator o ON o.id = ls.set_by "
        "WHERE ls.profile_id = %s", (profile_id,)).fetchall()}
    out = []
    for r in rows:
        item = public(r)
        st = statuses.get(r["platform"])
        item["login_status"] = (
            {"state": st["state"], "set_by": st["set_by_name"], "set_at": st["set_at"]} if st else None
        )
        out.append(item)
    return out


def _check_totp_seed(seed: str) -> str:
    seed = seed.replace(" ", "").upper()
    try:
        pyotp.TOTP(seed).now()
    except Exception:
        raise ServiceError("bad_totp_seed", "Khóa 2FA (TOTP) không hợp lệ.") from None
    return seed


def _store_credentials(conn: psycopg.Connection, ctx: Ctx, account_id: UUID, data: dict[str, Any]) -> list[str]:
    current = conn.execute("SELECT * FROM account_credential WHERE account_ref_id = %s FOR UPDATE",
                           (account_id,)).fetchone()
    if current is None:
        conn.execute("INSERT INTO account_credential (account_ref_id, updated_by) VALUES (%s, %s)",
                     (account_id, ctx.operator_id))
        current = {"password_secret_id": None, "totp_secret_id": None, "recovery_secret_id": None}
    changed = []
    if data.get("login_id") is not None:
        conn.execute("UPDATE account_credential SET login_id = %s WHERE account_ref_id = %s",
                     (data["login_id"].strip()[:200], account_id))
        changed.append("login_id")
    for field, column, kind, check in (
        ("password", "password_secret_id", "account_password", None),
        ("totp_seed", "totp_secret_id", "account_totp_seed", _check_totp_seed),
        ("recovery", "recovery_secret_id", "account_recovery", None),
    ):
        value = data.get(field)
        if value is None:
            continue
        new_id = store_secret(conn, ctx.workspace_id, kind, check(value) if check else value) if value else None
        conn.execute(f"UPDATE account_credential SET {column} = %s WHERE account_ref_id = %s", (new_id, account_id))
        if current[column]:
            delete_secret(conn, current[column])
        changed.append(field)
    if changed:
        conn.execute("UPDATE account_credential SET updated_by = %s, updated_at = now() WHERE account_ref_id = %s",
                     (ctx.operator_id, account_id))
    return changed


def add_account(conn: psycopg.Connection, ctx: Ctx, profile_id: UUID, data: dict[str, Any]) -> dict[str, Any]:
    _require_manage(conn, ctx, profile_id)
    platform = (data.get("platform") or "").strip().lower()
    handle = (data.get("handle") or "").strip()
    if not _PLATFORM.match(platform):
        raise ServiceError("bad_platform", "Nền tảng chỉ gồm chữ thường, số, '-', '_' hoặc '.' (vd. facebook).")
    if not 1 <= len(handle) <= 200:
        raise ServiceError("bad_handle", "Tên tài khoản cần 1–200 ký tự.")
    taken = conn.execute(
        """SELECT a.profile_id, p.name FROM account_ref a JOIN browser_profile p ON p.id = a.profile_id
           WHERE a.workspace_id = %s AND a.platform = %s AND lower(a.handle) = lower(%s) AND a.unbound_at IS NULL""",
        (ctx.workspace_id, platform, handle)).fetchone()
    if taken:
        raise Conflict("account_in_use", f"Tài khoản này đang gắn với profile {taken['name']}.")
    if conn.execute("SELECT 1 FROM account_ref WHERE profile_id = %s AND platform = %s AND unbound_at IS NULL",
                    (profile_id, platform)).fetchone():
        raise Conflict("platform_taken", "Profile đã có một tài khoản của nền tảng này.")
    try:
        with conn.transaction():
            row = conn.execute(
                """INSERT INTO account_ref (workspace_id, profile_id, platform, handle, display_label, created_by)
                   VALUES (%s, %s, %s, %s, %s, %s) RETURNING id""",
                (ctx.workspace_id, profile_id, platform, handle, (data.get("display_label") or "")[:120], ctx.operator_id),
            ).fetchone()
    except psycopg.errors.UniqueViolation:
        raise Conflict("platform_taken", "Profile đã có một tài khoản của nền tảng này.") from None
    except psycopg.errors.CheckViolation:
        raise Conflict("account_rotation", "Profile này từng giữ tài khoản khác của nền tảng đó; không gắn tài khoản khác "
                       "(một thiết bị, một tài khoản).") from None
    changed = _store_credentials(conn, ctx, row["id"], data)
    audit(conn, ctx, "vault.account_add", target_kind="account", target_id=row["id"], profile_id=profile_id,
          details={"platform": platform, "fields": changed})
    return public(_account(conn, ctx, row["id"]))


def update_credentials(conn: psycopg.Connection, ctx: Ctx, account_id: UUID, data: dict[str, Any]) -> dict[str, Any]:
    acc = _account(conn, ctx, account_id, lock=True)
    _require_manage(conn, ctx, acc["profile_id"])
    changed = _store_credentials(conn, ctx, account_id, data)
    audit(conn, ctx, "vault.credentials_update", target_kind="account", target_id=account_id,
          profile_id=acc["profile_id"], details={"fields": changed})
    return public(_account(conn, ctx, account_id))


def unbind(conn: psycopg.Connection, ctx: Ctx, account_id: UUID) -> None:
    acc = _account(conn, ctx, account_id, lock=True)
    rbac.require_admin_or_self_owned(conn, ctx, acc["profile_id"])
    conn.execute("UPDATE account_ref SET unbound_at = now() WHERE id = %s", (account_id,))
    audit(conn, ctx, "vault.account_unbind", target_kind="account", target_id=account_id, profile_id=acc["profile_id"])


def set_login_status(conn: psycopg.Connection, ctx: Ctx, account_id: UUID, state: str) -> dict[str, Any]:
    acc = _account(conn, ctx, account_id)
    eff = rbac.effective(conn, ctx, acc["profile_id"])
    if not (eff.can_run or eff.can_edit_config):
        raise Forbidden("permission_denied", "Bạn không có quyền cập nhật trạng thái đăng nhập.")
    if state not in LOGIN_STATES:
        raise ServiceError("bad_login_state", "Trạng thái đăng nhập không hợp lệ.")
    conn.execute(
        """INSERT INTO login_status (profile_id, platform, state, set_by) VALUES (%s, %s, %s, %s)
           ON CONFLICT (profile_id, platform) DO UPDATE SET state = EXCLUDED.state, set_by = EXCLUDED.set_by, set_at = now()""",
        (acc["profile_id"], acc["platform"], state, ctx.operator_id))
    audit(conn, ctx, "vault.login_status", target_kind="account", target_id=account_id,
          profile_id=acc["profile_id"], details={"state": state})
    return {"state": state}


def _plaintext_gate(conn: psycopg.Connection, ctx: Ctx, acc: dict[str, Any], action: str) -> None:
    op = conn.execute("SELECT mfa_enabled FROM operator WHERE id = %s", (ctx.operator_id,)).fetchone()
    if not op or not op["mfa_enabled"]:
        audit_detached(ctx, action, target_kind="account", target_id=acc["id"], profile_id=acc["profile_id"],
              result="denied", details={"reason": "mfa_not_enrolled"})
        raise Forbidden("mfa_enrollment_required", "Cần bật xác thực hai lớp trước khi xem dữ liệu vault.",
                        action="enroll_mfa")
    eff = rbac.effective(conn, ctx, acc["profile_id"])
    if not eff.can_view_credentials:
        audit_detached(ctx, action, target_kind="account", target_id=acc["id"], profile_id=acc["profile_id"],
              result="denied", details={"reason": "permission"})
        raise Forbidden("permission_denied", "Bạn không có quyền xem thông tin đăng nhập của profile này.",
                        action="contact_admin")
    if not budget.take(ctx.operator_id):
        audit_detached(ctx, action, target_kind="account", target_id=acc["id"], profile_id=acc["profile_id"],
              result="denied", details={"reason": "rate_limited"})
        raise ServiceError("vault_rate_limited", "Đã xem quá nhiều lần trong một giờ. Thử lại sau.", status=429)


def reveal_password(conn: psycopg.Connection, ctx: Ctx, account_id: UUID) -> dict[str, Any]:
    acc = _account(conn, ctx, account_id)
    _plaintext_gate(conn, ctx, acc, "vault.reveal_password")
    if not acc["password_secret_id"]:
        raise NotFound("no_password", "Tài khoản chưa lưu mật khẩu.")
    value = read_secret(conn, acc["password_secret_id"], "account_password")
    audit(conn, ctx, "vault.reveal_password", target_kind="account", target_id=account_id, profile_id=acc["profile_id"])
    return {"password": value, "login_id": acc["login_id"] or ""}


def current_totp(conn: psycopg.Connection, ctx: Ctx, account_id: UUID) -> dict[str, Any]:
    acc = _account(conn, ctx, account_id)
    _plaintext_gate(conn, ctx, acc, "vault.current_totp")
    if not acc["totp_secret_id"]:
        raise NotFound("no_totp", "Tài khoản chưa lưu khóa 2FA.")
    seed = read_secret(conn, acc["totp_secret_id"], "account_totp_seed")
    totp = pyotp.TOTP(seed)
    now = time.time()
    audit(conn, ctx, "vault.current_totp", target_kind="account", target_id=account_id, profile_id=acc["profile_id"])
    # Rounded up: a code with 0.4 s left is still valid now; never report "0 s".
    return {"code": totp.at(now), "valid_for_s": math.ceil(totp.interval - now % totp.interval)}
