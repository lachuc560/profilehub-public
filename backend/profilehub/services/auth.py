"""Operator login, sessions, CSRF and TOTP MFA (IMPLEMENTATION_PLAN §2.1).

- Sessions are random 32-byte tokens in an HttpOnly cookie; only their SHA-256
  is stored. Every session carries the operator's auth_epoch: revoking access
  or changing a role bumps the epoch and ends every older session.
- CSRF: double submit bound to the session (the hash of the CSRF token is
  stored with the session); every mutation must echo it in X-CSRF-Token.
- MFA: admins (and anyone with vault access, later) must have TOTP. A session
  that has not passed MFA can only reach the MFA endpoints.
"""

from __future__ import annotations

import hashlib
import secrets
import threading
import time
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

import psycopg
import pyotp

from ..security import passwords
from .common import (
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


def _hash(token: str) -> bytes:
    return hashlib.sha256(token.encode("utf-8")).digest()


class AuthError(ServiceError):
    status = 401


class RateLimited(ServiceError):
    status = 429


class _Limiter:
    """Login attempts per (email, ip) in a sliding window. In-process: the
    control plane is one process (modular monolith)."""

    def __init__(self, limit: int, window_s: float = 900.0) -> None:
        self.limit = limit
        self.window = window_s
        self._hits: dict[tuple[str, str], list[float]] = {}
        self._lock = threading.Lock()

    def hit(self, key: tuple[str, str]) -> bool:
        now = time.monotonic()
        with self._lock:
            if len(self._hits) > 1000:
                self._hits = {
                    k: v for k, v in ((k, [t for t in ts if now - t < self.window]) for k, ts in self._hits.items())
                    if v
                }
            hits = [t for t in self._hits.get(key, []) if now - t < self.window]
            hits.append(now)
            self._hits[key] = hits
            return len(hits) <= self.limit

    def remaining(self, key: tuple[str, str]) -> int:
        now = time.monotonic()
        with self._lock:
            hits = [t for t in self._hits.get(key, []) if now - t < self.window]
            if not hits:
                self._hits.pop(key, None)
            else:
                self._hits[key] = hits
            return max(0, self.limit - len(hits))

    def reset(self, key: tuple[str, str]) -> None:
        with self._lock:
            self._hits.pop(key, None)


limiter = _Limiter(limit=10)
mfa_limiter = _Limiter(limit=10, window_s=900.0)


def _rotate_session(conn: psycopg.Connection, session_id: UUID) -> tuple[str, str]:
    token, csrf = secrets.token_urlsafe(32), secrets.token_urlsafe(24)
    conn.execute(
        "UPDATE operator_session SET token_hash = %s, csrf_hash = %s WHERE id = %s",
        (_hash(token), _hash(csrf), session_id),
    )
    return token, csrf


@dataclass(frozen=True)
class SessionInfo:
    ctx: Ctx
    mfa_passed: bool
    mfa_enabled: bool
    mfa_required: bool
    email: str
    csrf_hash: bytes


@dataclass(frozen=True)
class NewSession:
    token: str
    csrf: str
    info: SessionInfo


def _create_session(conn: psycopg.Connection, op: dict, ip: str | None, ua: str | None,
                    idle_minutes: int, absolute_hours: int, mfa_passed: bool) -> NewSession:
    token = secrets.token_urlsafe(32)
    csrf = secrets.token_urlsafe(24)
    now = datetime.now(UTC)
    row = conn.execute(
        """INSERT INTO operator_session (operator_id, token_hash, csrf_hash, auth_epoch, mfa_passed,
                                         idle_expires_at, absolute_expires_at, ip, user_agent)
           VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s) RETURNING id""",
        (op["id"], _hash(token), _hash(csrf), op["auth_epoch"], mfa_passed,
         now + timedelta(minutes=idle_minutes), now + timedelta(hours=absolute_hours), ip, (ua or "")[:300]),
    ).fetchone()
    ctx = Ctx(op["id"], op["workspace_id"], op["role"], op["name"], row["id"], ip)
    info = SessionInfo(ctx, mfa_passed, op["mfa_enabled"], op["mfa_required"], op["email"], _hash(csrf))
    return NewSession(token, csrf, info)


def login(conn: psycopg.Connection, email: str, password: str, ip: str | None, ua: str | None,
          idle_minutes: int = 30, absolute_hours: int = 12) -> NewSession:
    key = ((email or "").strip().lower(), ip or "")
    if not limiter.hit(key):
        raise RateLimited("login_rate_limited", "Đăng nhập sai quá nhiều lần. Thử lại sau 15 phút.",
                          action="wait")
    op = conn.execute(
        "SELECT * FROM operator WHERE lower(email) = lower(%s) AND disabled_at IS NULL", (email.strip(),)
    ).fetchone()
    ok = passwords.verify_password(op["password_hash"] if op else None, password)
    if not op or not ok:
        if op:
            ws_ctx = Ctx(None, op["workspace_id"], "system", ip=ip, actor_kind="system")
            audit_detached(ws_ctx, "auth.login", target_kind="operator", target_id=op["id"], result="denied")
        raise AuthError("invalid_credentials", "Email hoặc mật khẩu không đúng.")
    limiter.reset(key)
    if passwords.needs_rehash(op["password_hash"]):
        conn.execute("UPDATE operator SET password_hash = %s WHERE id = %s",
                     (passwords.hash_password(password), op["id"]))
    # Without MFA configured and not required, the password alone completes login.
    mfa_passed = not op["mfa_enabled"] and not op["mfa_required"]
    session = _create_session(conn, op, ip, ua, idle_minutes, absolute_hours, mfa_passed)
    audit(conn, session.info.ctx, "auth.login", target_kind="operator", target_id=op["id"],
          details={"mfa_pending": not mfa_passed})
    return session


def resolve_session(conn: psycopg.Connection, token: str | None, idle_minutes: int = 30) -> SessionInfo:
    if not token:
        raise AuthError("not_logged_in", "Bạn cần đăng nhập.", action="login")
    row = conn.execute(
        """SELECT s.id AS session_id, s.auth_epoch AS session_epoch, s.mfa_passed, s.idle_expires_at,
                  s.absolute_expires_at, s.revoked_at, s.ip, s.csrf_hash,
                  o.id, o.workspace_id, o.role, o.name, o.email, o.auth_epoch, o.disabled_at,
                  o.mfa_enabled, o.mfa_required
           FROM operator_session s JOIN operator o ON o.id = s.operator_id
           WHERE s.token_hash = %s""",
        (_hash(token),),
    ).fetchone()
    now = datetime.now(UTC)
    if (
        row is None
        or row["revoked_at"] is not None
        or row["disabled_at"] is not None
        or row["session_epoch"] != row["auth_epoch"]
        or row["idle_expires_at"] <= now
        or row["absolute_expires_at"] <= now
    ):
        raise AuthError("session_expired", "Phiên đăng nhập đã hết hạn. Hãy đăng nhập lại.", action="login")
    # Sliding idle window, never beyond the absolute expiry.
    idle = min(now + timedelta(minutes=idle_minutes), row["absolute_expires_at"])
    conn.execute("UPDATE operator_session SET last_seen_at = %s, idle_expires_at = %s WHERE id = %s",
                 (now, idle, row["session_id"]))
    ctx = Ctx(row["id"], row["workspace_id"], row["role"], row["name"], row["session_id"],
              str(row["ip"]) if row["ip"] else None)
    return SessionInfo(ctx, row["mfa_passed"], row["mfa_enabled"], row["mfa_required"], row["email"],
                       bytes(row["csrf_hash"]))


def check_csrf(info: SessionInfo, presented: str | None) -> None:
    if not presented or not secrets.compare_digest(_hash(presented), info.csrf_hash):
        raise Forbidden("csrf_failed", "Yêu cầu không hợp lệ (CSRF). Tải lại trang rồi thử lại.", action="reload")


def require_mfa_passed(info: SessionInfo) -> None:
    if not info.mfa_passed:
        if info.mfa_required and not info.mfa_enabled:
            raise Forbidden("mfa_enrollment_required", "Tài khoản cần bật xác thực hai lớp (TOTP) trước.",
                            action="enroll_mfa")
        raise Forbidden("mfa_required", "Nhập mã xác thực hai lớp để tiếp tục.", action="verify_mfa")


def logout(conn: psycopg.Connection, info: SessionInfo) -> None:
    conn.execute("UPDATE operator_session SET revoked_at = now() WHERE id = %s", (info.ctx.session_id,))
    audit(conn, info.ctx, "auth.logout")


def _accept_totp(conn: psycopg.Connection, operator_id: UUID, seed: str, code: str) -> bool:
    """Verify a code and refuse a step that was already used (replay)."""
    code = (code or "").strip().replace(" ", "")
    if not passwords.verify_totp(seed, code):
        return False
    totp = pyotp.TOTP(seed)
    now = int(time.time())
    step = next((now // 30 + d for d in (0, -1, 1) if totp.at((now // 30 + d) * 30) == code), None)
    if step is None:
        return False
    updated = conn.execute(
        """UPDATE operator SET mfa_last_step = %s
           WHERE id = %s AND (mfa_last_step IS NULL OR mfa_last_step < %s) RETURNING id""",
        (step, operator_id, step),
    ).fetchone()
    return updated is not None


def verify_mfa(conn: psycopg.Connection, info: SessionInfo, code: str) -> tuple[str, str]:
    rate_key = ("mfa_verify", str(info.ctx.operator_id))
    if mfa_limiter.remaining(rate_key) == 0:
        raise RateLimited("rate_limited", "Quá nhiều lần thử mã xác thực. Đợi 15 phút rồi thử lại.")
    op = conn.execute("SELECT * FROM operator WHERE id = %s", (info.ctx.operator_id,)).fetchone()
    if not op["mfa_enabled"] or op["totp_secret_id"] is None:
        raise ServiceError("mfa_not_enabled", "Tài khoản chưa bật xác thực hai lớp.", action="enroll_mfa")
    seed = read_secret(conn, op["totp_secret_id"], "operator_totp_seed")
    if not _accept_totp(conn, op["id"], seed, code):
        mfa_limiter.hit(rate_key)
        audit_detached(info.ctx, "auth.mfa_verify", result="denied")
        # 400, not 401: the session is still valid, only the code was wrong.
        raise ServiceError("mfa_invalid", "Mã xác thực không đúng hoặc đã dùng.")
    mfa_limiter.reset(rate_key)
    conn.execute("UPDATE operator_session SET mfa_passed = true WHERE id = %s", (info.ctx.session_id,))
    tokens = _rotate_session(conn, info.ctx.session_id)
    audit(conn, info.ctx, "auth.mfa_verify")
    return tokens


def start_enrollment(conn: psycopg.Connection, info: SessionInfo) -> dict:
    """Create a pending TOTP seed (stored encrypted, not active) and return it
    once for the authenticator app. Calling again replaces the pending seed."""
    op = conn.execute("SELECT * FROM operator WHERE id = %s FOR UPDATE", (info.ctx.operator_id,)).fetchone()
    if op["mfa_enabled"]:
        raise ServiceError("mfa_already_enabled", "Xác thực hai lớp đã bật.")
    seed = passwords.new_totp_seed()
    secret_id = store_secret(conn, op["workspace_id"], "operator_totp_seed", seed)
    old = op["totp_secret_id"]
    conn.execute("UPDATE operator SET totp_secret_id = %s, updated_at = now() WHERE id = %s", (secret_id, op["id"]))
    if old is not None:
        delete_secret(conn, old)
    audit(conn, info.ctx, "auth.mfa_enroll_start", target_kind="operator", target_id=op["id"])
    return {"seed": seed, "otpauth_uri": passwords.totp_uri(seed, op["email"])}


def confirm_enrollment(conn: psycopg.Connection, info: SessionInfo, code: str) -> tuple[str, str]:
    rate_key = ("mfa_confirm", str(info.ctx.operator_id))
    if mfa_limiter.remaining(rate_key) == 0:
        raise RateLimited("rate_limited", "Quá nhiều lần thử mã xác thực. Đợi 15 phút rồi thử lại.")
    op = conn.execute("SELECT * FROM operator WHERE id = %s FOR UPDATE", (info.ctx.operator_id,)).fetchone()
    if op["mfa_enabled"]:
        raise ServiceError("mfa_already_enabled", "Xác thực hai lớp đã bật.")
    if op["totp_secret_id"] is None:
        raise ServiceError("mfa_not_started", "Hãy bắt đầu bật xác thực hai lớp trước.", action="enroll_mfa")
    seed = read_secret(conn, op["totp_secret_id"], "operator_totp_seed")
    if not _accept_totp(conn, op["id"], seed, code):
        mfa_limiter.hit(rate_key)
        raise ServiceError("mfa_invalid", "Mã không khớp với ứng dụng xác thực.")
    mfa_limiter.reset(rate_key)
    conn.execute("UPDATE operator SET mfa_enabled = true, updated_at = now() WHERE id = %s", (op["id"],))
    conn.execute("UPDATE operator_session SET mfa_passed = true WHERE id = %s", (info.ctx.session_id,))
    tokens = _rotate_session(conn, info.ctx.session_id)
    audit(conn, info.ctx, "auth.mfa_enroll", target_kind="operator", target_id=op["id"])
    return tokens


def revoke_operator_access(conn: psycopg.Connection, ctx: Ctx, operator_id: UUID, reason: str) -> None:
    """Offboarding / role change: one transaction ends every session."""
    conn.execute("UPDATE operator SET auth_epoch = auth_epoch + 1, updated_at = now() WHERE id = %s",
                 (operator_id,))
    conn.execute("UPDATE operator_session SET revoked_at = now() WHERE operator_id = %s AND revoked_at IS NULL",
                 (operator_id,))
    audit(conn, ctx, "operator.revoke_sessions", target_kind="operator", target_id=operator_id,
          details={"reason": reason})


def change_password(
    conn: psycopg.Connection,
    info: SessionInfo,
    current_password: str,
    new_password: str,
) -> dict[str, Any]:
    """Rotate the operator's password and revoke all other active sessions."""
    rate_key = ("change_password", str(info.ctx.operator_id))
    if mfa_limiter.remaining(rate_key) == 0:
        raise RateLimited("rate_limited", "Quá nhiều lần thử đổi mật khẩu. Đợi 15 phút rồi thử lại.")
    op = conn.execute("SELECT * FROM operator WHERE id = %s FOR UPDATE", (info.ctx.operator_id,)).fetchone()
    if op is None or not passwords.verify_password(op["password_hash"], current_password):
        mfa_limiter.hit(rate_key)
        raise ServiceError("invalid_password", "Mật khẩu hiện tại không đúng.")
    mfa_limiter.reset(rate_key)
    if new_password == current_password:
        raise ServiceError("same_password", "Mật khẩu mới phải khác mật khẩu hiện tại.")
    try:
        new_hash = passwords.hash_password(new_password)
    except passwords.WeakPassword as e:
        raise ServiceError("weak_password", f"Mật khẩu yếu: {e}.") from e
    new_epoch = conn.execute(
        "UPDATE operator SET password_hash = %s, auth_epoch = auth_epoch + 1, updated_at = now() "
        "WHERE id = %s RETURNING auth_epoch",
        (new_hash, op["id"]),
    ).fetchone()["auth_epoch"]
    conn.execute("UPDATE operator_session SET auth_epoch = %s WHERE id = %s", (new_epoch, info.ctx.session_id))
    tokens = _rotate_session(conn, info.ctx.session_id)
    revoked = conn.execute(
        "UPDATE operator_session SET revoked_at = now() WHERE operator_id = %s AND id <> %s AND revoked_at IS NULL",
        (op["id"], info.ctx.session_id),
    ).rowcount
    audit(conn, info.ctx, "auth.change_password", target_kind="operator", target_id=op["id"],
          details={"revoked_other_sessions": revoked})
    return {"ok": True, "revoked_other_sessions": revoked, "_tokens": tokens}


def reset_mfa(
    conn: psycopg.Connection,
    info: SessionInfo,
    current_password: str,
    current_code: str,
) -> dict[str, Any]:
    """Replace the operator's TOTP seed after verifying password + current TOTP."""
    rate_key = ("mfa_reset", str(info.ctx.operator_id))
    if mfa_limiter.remaining(rate_key) == 0:
        raise RateLimited("rate_limited", "Quá nhiều lần thử đặt lại 2FA. Đợi 15 phút rồi thử lại.")
    op = conn.execute("SELECT * FROM operator WHERE id = %s FOR UPDATE", (info.ctx.operator_id,)).fetchone()
    if op is None or not op["mfa_enabled"] or op["totp_secret_id"] is None:
        raise ServiceError("mfa_not_enabled", "Tài khoản chưa bật xác thực hai lớp.")
    if not passwords.verify_password(op["password_hash"], current_password):
        mfa_limiter.hit(rate_key)
        raise ServiceError("invalid_password", "Mật khẩu hiện tại không đúng.")
    old_seed = read_secret(conn, op["totp_secret_id"], "operator_totp_seed")
    if not _accept_totp(conn, op["id"], old_seed, current_code):
        mfa_limiter.hit(rate_key)
        raise ServiceError("mfa_invalid", "Mã xác thực hiện tại không đúng hoặc đã dùng.")
    mfa_limiter.reset(rate_key)
    seed = passwords.new_totp_seed()
    new_secret_id = store_secret(conn, op["workspace_id"], "operator_totp_seed", seed)
    old_secret_id = op["totp_secret_id"]
    conn.execute(
        "UPDATE operator SET totp_secret_id = %s, mfa_enabled = false, mfa_last_step = NULL, updated_at = now() "
        "WHERE id = %s",
        (new_secret_id, op["id"]),
    )
    delete_secret(conn, old_secret_id)
    conn.execute("UPDATE operator_session SET mfa_passed = false WHERE id = %s", (info.ctx.session_id,))
    conn.execute(
        "UPDATE operator_session SET revoked_at = now() WHERE operator_id = %s AND id <> %s AND revoked_at IS NULL",
        (op["id"], info.ctx.session_id),
    )
    audit(conn, info.ctx, "auth.mfa_reset", target_kind="operator", target_id=op["id"])
    return {"seed": seed, "otpauth_uri": passwords.totp_uri(seed, op["email"])}


def list_sessions(conn: psycopg.Connection, info: SessionInfo) -> list[dict[str, Any]]:
    rows = conn.execute(
        """SELECT s.id, s.created_at, s.last_seen_at, s.idle_expires_at, s.absolute_expires_at, s.ip, s.user_agent
           FROM operator_session s
           JOIN operator o ON o.id = s.operator_id
           WHERE s.operator_id = %s
             AND s.revoked_at IS NULL
             AND s.auth_epoch = o.auth_epoch
             AND s.idle_expires_at > now()
             AND s.absolute_expires_at > now()
           ORDER BY (s.id = %s) DESC, s.last_seen_at DESC""",
        (info.ctx.operator_id, info.ctx.session_id),
    ).fetchall()
    return [
        {
            "id": r["id"],
            "created_at": r["created_at"],
            "last_seen_at": r["last_seen_at"],
            "idle_expires_at": r["idle_expires_at"],
            "absolute_expires_at": r["absolute_expires_at"],
            "ip": str(r["ip"]) if r["ip"] else None,
            "user_agent": r["user_agent"],
            "current": r["id"] == info.ctx.session_id,
        }
        for r in rows
    ]


def revoke_session(conn: psycopg.Connection, info: SessionInfo, session_id: UUID) -> dict[str, Any]:
    if session_id == info.ctx.session_id:
        raise ServiceError("current_session", "Dùng nút Đăng xuất để kết thúc phiên hiện tại.")
    row = conn.execute(
        "UPDATE operator_session SET revoked_at = now() "
        "WHERE id = %s AND operator_id = %s AND revoked_at IS NULL RETURNING id",
        (session_id, info.ctx.operator_id),
    ).fetchone()
    if row is None:
        raise NotFound("session_not_found", "Không tìm thấy phiên đăng nhập.")
    audit(conn, info.ctx, "auth.session_revoke", target_kind="operator", target_id=info.ctx.operator_id,
          details={"session_id": str(session_id)})
    return {"ok": True}


def revoke_other_sessions(conn: psycopg.Connection, info: SessionInfo) -> dict[str, Any]:
    count = conn.execute(
        "UPDATE operator_session SET revoked_at = now() WHERE operator_id = %s AND id <> %s AND revoked_at IS NULL",
        (info.ctx.operator_id, info.ctx.session_id),
    ).rowcount
    audit(conn, info.ctx, "auth.session_revoke_others", target_kind="operator", target_id=info.ctx.operator_id,
          details={"count": count})
    return {"ok": True, "revoked": count}
