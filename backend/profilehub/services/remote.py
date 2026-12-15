"""M3 Web Remote Viewer (Cloud Browser) authorization, SSRF validation, and Vault injection."""

from __future__ import annotations

import ipaddress
import math
import time
from typing import Any
from urllib.parse import urlsplit
from uuid import UUID

import psycopg
import pyotp

from . import rbac
from .common import Conflict, Ctx, Forbidden, NotFound, ServiceError, audit, read_secret

SUPPORTED_REMOTE_ENGINES = ("fingerprint_chromium", "shardx_chromium", "aliasmode_chromium", "chromaphore_chromium")


def validate_remote_url(url: str) -> str:
    """Ensure a runner remote URL is a ws/wss endpoint on loopback or private IP."""
    raw = (url or "").strip()
    parts = urlsplit(raw)
    if parts.scheme not in ("ws", "wss"):
        raise ServiceError("bad_remote_url", "Remote URL phải dùng ws:// hoặc wss://.")
    if parts.path != "/ph/remote" or not parts.hostname or not parts.port:
        raise ServiceError("bad_remote_url", "Remote URL không đúng định dạng /ph/remote.")
    try:
        ip = ipaddress.ip_address(parts.hostname)
    except ValueError as exc:
        raise ServiceError("bad_remote_url", "Remote host phải là địa chỉ IP nội bộ.") from exc
    if not (ip.is_loopback or ip.is_private):
        raise ServiceError("bad_remote_url", "Remote host không thuộc mạng nội bộ/loopback.")
    return raw


def _ws_to_http_paste(ws_url: str) -> str:
    parts = urlsplit(ws_url)
    scheme = "https" if parts.scheme == "wss" else "http"
    return f"{scheme}://{parts.netloc}/ph/paste"


def resolve_remote_target(
    conn: psycopg.Connection,
    ctx: Ctx,
    runtime_id: UUID,
    *,
    audit_action: str = "runtime.remote_attach",
) -> dict[str, Any]:
    """Verify the operator may attach to a live runtime and decrypt its runner token."""
    rt = conn.execute(
        """SELECT r.id, r.profile_id, r.worker_id, r.state, r.stop_confirmed_at,
                  r.requested_by, r.remote_url, r.remote_token_secret_id,
                  p.workspace_id, p.engine, p.deleted_at
           FROM runtime r
           JOIN browser_profile p ON p.id = r.profile_id
           WHERE r.id = %s AND p.workspace_id = %s AND p.deleted_at IS NULL""",
        (runtime_id, ctx.workspace_id),
    ).fetchone()
    if rt is None:
        raise NotFound("runtime_not_found", "Không tìm thấy phiên trình duyệt đang chạy.")
    rbac.require(conn, ctx, rt["profile_id"], "can_run")
    if rt["stop_confirmed_at"] is not None or rt["state"] != "running":
        raise Conflict("runtime_not_running", "Phiên trình duyệt chưa sẵn sàng hoặc đã đóng.")
    if rt["requested_by"] not in (None, ctx.operator_id) and not ctx.is_admin:
        raise Forbidden("not_holder", "Chỉ người đang mở profile hoặc admin mới điều khiển được.")
    if rt["engine"] not in SUPPORTED_REMOTE_ENGINES:
        raise ServiceError(
            "unsupported_engine",
            "Engine này chưa hỗ trợ xem trực tiếp trên web.",
            status=400,
        )
    if not rt["remote_url"] or not rt["remote_token_secret_id"]:
        raise Conflict("remote_unavailable", "Phiên này chưa mở kênh điều khiển từ xa.")
    ws_url = validate_remote_url(rt["remote_url"])
    token = read_secret(conn, rt["remote_token_secret_id"], "runtime_control_token")
    audit(
        conn,
        ctx,
        audit_action,
        target_kind="runtime",
        target_id=runtime_id,
        profile_id=rt["profile_id"],
        details={"worker_id": rt["worker_id"], "engine": rt["engine"]},
    )
    return {
        "runtime_id": rt["id"],
        "profile_id": rt["profile_id"],
        "ws_url": ws_url,
        "paste_url": _ws_to_http_paste(ws_url),
        "token": token,
    }


def prepare_credential_injection(
    conn: psycopg.Connection,
    ctx: Ctx,
    runtime_id: UUID,
    account_id: UUID,
    field: str,
) -> tuple[str, str, str]:
    """Resolve a Vault field (`login_id` | `password` | `totp`) for 1-click paste into a live runtime."""
    if field not in ("login_id", "password", "totp"):
        raise ServiceError("bad_field", "Trường cần dán phải là login_id, password hoặc totp.")

    target = resolve_remote_target(conn, ctx, runtime_id, audit_action="runtime.inject_credential")
    acc = conn.execute(
        """SELECT a.id, a.profile_id, a.platform,
                  c.login_id, c.password_secret_id, c.totp_secret_id
           FROM account_ref a
           LEFT JOIN account_credential c ON c.account_ref_id = a.id
           WHERE a.id = %s AND a.workspace_id = %s AND a.unbound_at IS NULL""",
        (account_id, ctx.workspace_id),
    ).fetchone()
    if acc is None or acc["profile_id"] != target["profile_id"]:
        raise NotFound("account_not_found", "Không tìm thấy tài khoản gắn với profile đang mở.")

    if field == "login_id":
        value = (acc["login_id"] or "").strip()
        if not value:
            raise NotFound("no_login_id", "Tài khoản chưa lưu Login ID.")
        return target["paste_url"], target["token"], value

    eff = rbac.effective(conn, ctx, acc["profile_id"])
    if not eff.can_view_credentials:
        raise Forbidden(
            "permission_denied",
            "Bạn không có quyền xem thông tin đăng nhập của profile này.",
            action="contact_admin",
        )
    if field == "password":
        if not acc["password_secret_id"]:
            raise NotFound("no_password", "Tài khoản chưa lưu mật khẩu.")
        value = read_secret(conn, acc["password_secret_id"], "account_password")
        return target["paste_url"], target["token"], value

    if not acc["totp_secret_id"]:
        raise NotFound("no_totp", "Tài khoản chưa lưu khóa 2FA.")
    seed = read_secret(conn, acc["totp_secret_id"], "account_totp_seed")
    value = pyotp.TOTP(seed).at(time.time())
    return target["paste_url"], target["token"], value
