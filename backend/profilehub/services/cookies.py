"""Cookies in and out of a profile, and moving a desktop profile to another
machine (D3, ADR-006).

- Export: the cookies of the profile's last SAVED session (closed profile),
  read from its newest snapshot: a checkpoint overlay holds them as Playwright
  storage state; a desktop full holds the copy its runner wrote at the clean
  close (runtime/portable.py). Decrypted here, in the control
  plane, for someone allowed to export sessions; the audit keeps the count,
  never a value.
- Import: a cookie file (Playwright / Cookie-Editor / EditThisCookie JSON, or
  Netscape cookies.txt) goes to the vault and into the browser at the
  profile's next start; from then on it is part of the profile's session.
- Transfer: an admin gives a closed desktop profile another home machine of
  the same OS. Its data follows: the full restores there, and the cookies come
  from the saved copy, because Windows ties the cookie store on disk to the
  machine that wrote it (DPAPI).
"""

from __future__ import annotations

import io
import json
import re
import tarfile
import time
from typing import Any
from uuid import UUID

import psycopg

from ..agent.restore import RestoreRefused, open_verified, plan_restore
from ..coordinator import placement
from ..coordinator.core import INITIAL_FORMAT
from ..runtime.portable import FILE as PORTABLE_COOKIES
from . import rbac
from .common import Conflict, Ctx, NotFound, ServiceError, _key, audit, store_secret

MAX_COOKIES = 5000
MAX_TEXT = 5 * 1024 * 1024
_SAME_SITE = {"strict": "Strict", "lax": "Lax", "none": "None", "no_restriction": "None"}
_DOMAIN = re.compile(r"^\.?[A-Za-z0-9_.-]{1,253}$")


# --- parsing -----------------------------------------------------------------------


def _cookie(c: Any, n: int) -> dict[str, Any]:
    """One cookie in Playwright's add_cookies shape, from any of the usual exports."""
    if not isinstance(c, dict):
        raise ServiceError("cookies_bad_format", f"Cookie thứ {n} không phải một đối tượng.")
    name, value = c.get("name"), c.get("value", "")
    domain = c.get("domain") or c.get("host")
    if not isinstance(name, str) or not name or len(name) > 4096:
        raise ServiceError("cookies_bad_format", f"Cookie thứ {n}: thiếu tên.")
    if not isinstance(value, str) or len(name) + len(value) > 8192:
        raise ServiceError("cookies_bad_format", f"Cookie thứ {n} ({name}): giá trị không hợp lệ.")
    if not isinstance(domain, str) or not _DOMAIN.match(domain):
        raise ServiceError("cookies_bad_format", f"Cookie thứ {n} ({name}): domain không hợp lệ.")
    path = c.get("path") or "/"
    if not isinstance(path, str) or not path.startswith("/"):
        raise ServiceError("cookies_bad_format", f"Cookie thứ {n} ({name}): path phải bắt đầu bằng /.")
    expires = c.get("expires", c.get("expirationDate"))
    if c.get("session") is True or expires in (None, "", -1):
        expires = -1
    try:
        expires = float(expires)
    except (TypeError, ValueError):
        raise ServiceError("cookies_bad_format", f"Cookie thứ {n} ({name}): thời hạn không hợp lệ.") from None
    if expires != -1 and expires <= 0:
        expires = -1
    secure = bool(c.get("secure"))
    out = {"name": name, "value": value, "domain": domain, "path": path, "expires": expires,
           "httpOnly": bool(c.get("httpOnly")), "secure": secure}
    same = _SAME_SITE.get(str(c.get("sameSite") or "").lower())
    if same == "None" and not secure:
        same = "Lax"  # browsers refuse SameSite=None without Secure
    if same:
        out["sameSite"] = same
    return out


def _netscape(text: str) -> list[dict[str, Any]]:
    rows = []
    for line in text.splitlines():
        http_only = line.startswith("#HttpOnly_")
        if http_only:
            line = line[len("#HttpOnly_"):]
        if not line.strip() or line.startswith("#"):
            continue
        parts = line.split("\t")
        if len(parts) != 7:
            raise ServiceError("cookies_bad_format", "File cookies.txt cần 7 cột cách nhau bằng tab mỗi dòng.")
        domain, _sub, path, secure, expiry, name, value = parts
        rows.append({"domain": domain, "path": path, "secure": secure.upper() == "TRUE",
                     "expires": int(expiry) if expiry.strip().isdigit() and int(expiry) > 0 else -1,
                     "name": name, "value": value, "httpOnly": http_only})
    return rows


def parse_cookies(text: str) -> list[dict[str, Any]]:
    if not isinstance(text, str) or not text.strip():
        raise ServiceError("cookies_empty", "Chưa có cookie nào.")
    if len(text) > MAX_TEXT:
        raise ServiceError("cookies_too_large", "File cookie quá lớn (tối đa 5 MB).")
    text = text.strip()
    if text[0] in "[{":
        try:
            data = json.loads(text)
        except ValueError:
            raise ServiceError("cookies_bad_format", "Không đọc được JSON.") from None
        if isinstance(data, dict):
            data = data.get("cookies")  # Playwright storage state / this tool's export
        if not isinstance(data, list):
            raise ServiceError("cookies_bad_format", "JSON cần là một danh sách cookie.")
    else:
        data = _netscape(text)
    if not data:
        raise ServiceError("cookies_empty", "Chưa có cookie nào.")
    if len(data) > MAX_COOKIES:
        raise ServiceError("cookies_too_many", f"Tối đa {MAX_COOKIES} cookie mỗi lần.")
    out: dict[tuple[str, str, str], dict[str, Any]] = {}
    for n, c in enumerate(data, 1):
        ck = _cookie(c, n)
        out[(ck["name"], ck["domain"], ck["path"])] = ck  # a later duplicate wins
    return list(out.values())


# --- export ------------------------------------------------------------------------


def _profile(conn: psycopg.Connection, ctx: Ctx, profile_id: UUID, *, lock: bool = False) -> dict[str, Any]:
    row = conn.execute("SELECT * FROM browser_profile WHERE id = %s AND workspace_id = %s AND deleted_at IS NULL"
                       + (" FOR UPDATE" if lock else ""), (profile_id, ctx.workspace_id)).fetchone()
    if row is None:
        raise NotFound("profile_not_found", "Không tìm thấy profile.")
    return row


def saved_cookies(conn: psycopg.Connection, profile: dict[str, Any], store: Any, master_key: bytes) -> list[dict]:
    """The cookies of the newest committed session."""
    try:
        plan = plan_restore(conn, profile["id"])
    except RestoreRefused as e:
        raise ServiceError("no_saved_session", f"Chưa có phiên đã lưu: {e}") from None

    def open_(snap: dict[str, Any]) -> bytes:
        if store is None:
            raise ServiceError("store_unavailable", "Máy chủ chưa cấu hình kho dữ liệu.")
        return open_verified(store.get(snap["object_key"]), snap, master_key=master_key,
                             workspace_id=profile["workspace_id"], profile_id=profile["id"],
                             identity_version=plan.identity_version)

    if plan.overlay is not None:
        return list(json.loads(open_(plan.overlay))["state"].get("cookies") or [])
    if plan.full["format"] == INITIAL_FORMAT:
        return []
    with tarfile.open(fileobj=io.BytesIO(open_(plan.full)), mode="r:") as tar:
        try:
            member = tar.getmember(PORTABLE_COOKIES)
        except KeyError:
            raise ServiceError("no_portable_cookies", "Phiên đã lưu chưa có bản cookie xuất được. Mở rồi đóng profile "
                                                      "một lần trên máy của nó, rồi xuất lại.") from None
        f = tar.extractfile(member)
        return list(json.loads(f.read())["cookies"]) if f else []


def export_cookies(conn: psycopg.Connection, ctx: Ctx, profile_id: UUID, store: Any) -> dict[str, Any]:
    if not rbac.effective(conn, ctx, profile_id).can_export_session:
        raise rbac.Forbidden("permission_denied", "Bạn không có quyền xuất phiên của profile này.",
                             action="contact_admin")
    p = _profile(conn, ctx, profile_id)
    if placement.live_runtime(conn, profile_id) is not None:
        raise Conflict("profile_open", "Đóng profile trước khi xuất: phiên đang mở chưa được lưu.", action="close_first")
    cookies = saved_cookies(conn, p, store, _key())
    audit(conn, ctx, "profile.cookies_export", target_kind="profile", target_id=profile_id, profile_id=profile_id,
          details={"count": len(cookies), "rev": p["head_session_rev"]})
    return {"profile": {"id": str(p["id"]), "name": p["name"]}, "exported_at": time.time(), "format": "playwright",
            "rev": p["head_session_rev"], "cookies": cookies}


# --- import ------------------------------------------------------------------------


def _import_row(r: dict[str, Any]) -> dict[str, Any]:
    return {"id": r["id"], "count": r["cookie_count"], "domains": r["domains"], "created_at": r["created_at"],
            "created_by": r.get("created_by_name"), "applied_at": r["applied_at"]}


def import_cookies(conn: psycopg.Connection, ctx: Ctx, profile_id: UUID, text: str) -> dict[str, Any]:
    if not (ctx.is_admin or rbac.effective(conn, ctx, profile_id).can_edit_config):
        raise rbac.Forbidden("permission_denied", "Bạn không có quyền nhập cookie cho profile này.",
                             action="contact_admin")
    _profile(conn, ctx, profile_id)
    cookies = parse_cookies(text)
    domains = sorted({c["domain"].lstrip(".").lower() for c in cookies})
    secret = store_secret(conn, ctx.workspace_id, "cookie_import", json.dumps(cookies))
    row = conn.execute("""INSERT INTO cookie_import (workspace_id, profile_id, secret_id, cookie_count, domains, created_by)
                          VALUES (%s, %s, %s, %s, %s, %s) RETURNING *""",
                       (ctx.workspace_id, profile_id, secret, len(cookies), domains[:50], ctx.operator_id)).fetchone()
    audit(conn, ctx, "profile.cookies_import", target_kind="profile", target_id=profile_id, profile_id=profile_id,
          details={"count": len(cookies), "domains": domains[:20]})
    return _import_row(row)


def pending_imports(conn: psycopg.Connection, ctx: Ctx, profile_id: UUID) -> list[dict[str, Any]]:
    if not rbac.effective(conn, ctx, profile_id).can_view:
        raise NotFound("profile_not_found", "Không tìm thấy profile.")
    rows = conn.execute("""SELECT i.*, o.name AS created_by_name FROM cookie_import i
                           LEFT JOIN operator o ON o.id = i.created_by
                           WHERE i.profile_id = %s AND i.applied_at IS NULL AND i.cancelled_at IS NULL
                           ORDER BY i.created_at""", (profile_id,)).fetchall()
    return [_import_row(r) for r in rows]


def cancel_import(conn: psycopg.Connection, ctx: Ctx, profile_id: UUID, import_id: UUID) -> None:
    if not (ctx.is_admin or rbac.effective(conn, ctx, profile_id).can_edit_config):
        raise rbac.Forbidden("permission_denied", "Bạn không có quyền sửa profile này.", action="contact_admin")
    n = conn.execute("""UPDATE cookie_import SET cancelled_at = now() WHERE id = %s AND profile_id = %s
                        AND applied_at IS NULL AND cancelled_at IS NULL""", (import_id, profile_id)).rowcount
    if not n:
        raise NotFound("import_not_found", "Không còn lần nhập cookie này (đã áp dụng hoặc đã hủy).")
    audit(conn, ctx, "profile.cookies_import_cancel", target_kind="profile", target_id=profile_id,
          profile_id=profile_id, details={"import_id": str(import_id)})


def pending_for_launch(conn: psycopg.Connection, profile_id: UUID, runtime_id: UUID,
                       master_key: bytes) -> list[dict[str, Any]]:
    """Worker channel (launch material): every import not yet applied, oldest
    first (a later one wins), handed to this launch. They count as applied
    only when this runtime reaches running (core.activate)."""
    from .common import read_secret

    rows = conn.execute("""SELECT id, secret_id FROM cookie_import WHERE profile_id = %s AND applied_at IS NULL
                           AND cancelled_at IS NULL ORDER BY created_at""", (profile_id,)).fetchall()
    cookies: list[dict[str, Any]] = []
    for r in rows:
        cookies += json.loads(read_secret(conn, r["secret_id"], "cookie_import", master_key))
    if rows:
        conn.execute("UPDATE cookie_import SET runtime_id = %s WHERE id = ANY(%s)",
                     (runtime_id, [r["id"] for r in rows]))
    return cookies


# --- transfer ----------------------------------------------------------------------


def transfer(conn: psycopg.Connection, ctx: Ctx, profile_id: UUID, worker_id: str) -> None:
    """A closed desktop profile gets another home machine of the same OS."""
    rbac.require_admin(ctx)
    p = _profile(conn, ctx, profile_id, lock=True)
    if p["runtime_mode"] != "desktop":
        raise ServiceError("not_desktop", "Chỉ chuyển máy cho profile chạy trên máy nhân viên.")
    target = conn.execute("""SELECT w.id, w.host_os, w.owner_operator_id, o.workspace_id FROM worker w
                             JOIN operator o ON o.id = w.owner_operator_id WHERE w.id = %s""", (worker_id,)).fetchone()
    if target is None or target["workspace_id"] != ctx.workspace_id:
        raise ServiceError("bad_home_machine", "Không tìm thấy máy này.")
    if target["host_os"] != p["target_os"]:
        raise ServiceError("machine_os_mismatch", "Máy mới phải cùng hệ điều hành với profile: font, màn hình và thanh "
                                                  "cuộn là của máy thật.")
    if target["id"] == p["home_worker_id"]:
        return
    if placement.live_runtime(conn, profile_id) is not None:
        raise Conflict("profile_busy", "Đóng profile trước khi chuyển máy.", action="close_first")
    if p["lifecycle_state"] != "ready":
        raise Conflict("profile_not_ready", "Chỉ chuyển máy khi profile Sẵn sàng.")
    placement.cancel_for_profile(conn, profile_id, "transferred")
    conn.execute("UPDATE browser_profile SET home_worker_id = %s, updated_at = now() WHERE id = %s",
                 (target["id"], profile_id))
    audit(conn, ctx, "profile.transfer", target_kind="profile", target_id=profile_id, profile_id=profile_id,
          details={"from": p["home_worker_id"], "to": target["id"], "to_owner": str(target["owner_operator_id"])})
