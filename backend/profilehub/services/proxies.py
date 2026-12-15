"""Proxy records: one endpoint per account, what the vendor sold, and what it does.

Passwords live only in the encrypted `secret` table and are never returned;
lists show `scheme://host:port` and whether a password is set.

P1 adds the parts a vendor list needs to be usable in bulk: import a pasted list
(9proxy / any `scheme://user:pass@host:port` form), hand the free ones to profiles
in one call, check a proxy for real (`proxy_check`), and replace a dead one on a
closed profile with an audit entry. Rotation is a *vendor* property here
(`rotation`), not something the tool does behind a platform's back: the tool never
swaps a proxy on a live profile to dodge a check (docs/HANDOFF.md §7)."""

from __future__ import annotations

import ipaddress
import re
from datetime import UTC
from typing import Any
from urllib.parse import unquote, urlsplit
from uuid import UUID

import psycopg
from psycopg.types.json import Jsonb

from ..engines.contract import ProxyConfig
from ..vendor.foxprofile.proxy.proxy_parser import normalize_proxy
from . import proxy_probe, rbac
from .common import (
    Conflict,
    Ctx,
    NotFound,
    ServiceError,
    audit,
    delete_secret,
    read_secret,
    store_secret,
)

PROTOCOLS = ("http", "https", "socks5")
EXIT_POLICIES = ("static_ip", "country", "sticky_unpinned")
KINDS = ("unknown", "datacenter", "isp", "residential", "mobile")
ROTATIONS = ("static", "sticky", "rotating")
MAX_BULK = 500
EXPIRING_DAYS = 7
# The language a proxy's country normally speaks; used only to warn, never to block.
_LANG_BY_COUNTRY = {
    "VN": "vi", "US": "en", "GB": "en", "AU": "en", "CA": "en", "NZ": "en", "IE": "en", "SG": "en",
    "PH": "en", "IN": "en", "MY": "ms", "ID": "id", "TH": "th", "JP": "ja", "KR": "ko", "CN": "zh",
    "TW": "zh", "HK": "zh", "BR": "pt", "PT": "pt", "ES": "es", "MX": "es", "AR": "es", "CL": "es",
    "CO": "es", "FR": "fr", "BE": "fr", "DE": "de", "AT": "de", "CH": "de", "IT": "it", "NL": "nl",
    "PL": "pl", "RU": "ru", "UA": "uk", "TR": "tr", "SA": "ar", "AE": "ar", "EG": "ar", "IL": "he",
    "SE": "sv", "NO": "no", "DK": "da", "FI": "fi", "CZ": "cs", "RO": "ro", "HU": "hu", "GR": "el",
    "ZA": "en", "NG": "en", "KE": "en", "PK": "ur", "BD": "bn", "LK": "si", "NP": "ne",
}
_HOST = re.compile(r"^[A-Za-z0-9.-]{1,253}$")


def parse_proxy_text(text: str) -> dict[str, Any]:
    """Accepts `[scheme://][user:pass@]host:port` and `host:port:user:pass`
    (FoxProfile proxy_parser formats). Returns fields; raises ServiceError."""
    raw = normalize_proxy((text or "").strip())
    if not raw:
        raise ServiceError("proxy_empty", "Chưa nhập proxy.")
    if "://" not in raw:
        raw = "http://" + raw
    parts = urlsplit(raw)
    scheme = parts.scheme.lower()
    if scheme in ("socks5h", "sock5", "socks"):
        scheme = "socks5"
    if scheme not in PROTOCOLS:
        raise ServiceError("proxy_protocol", f"Giao thức proxy '{parts.scheme}' chưa hỗ trợ (http, https, socks5).")
    try:
        port = parts.port
    except ValueError:
        port = None
    if not parts.hostname or not port:
        raise ServiceError("proxy_format", "Proxy cần có host và port, ví dụ 203.0.113.5:8080.")
    return {
        "protocol": scheme,
        "host": parts.hostname,
        "port": port,
        "username": unquote(parts.username) if parts.username else None,
        "password": unquote(parts.password) if parts.password else None,
    }


def _validate(fields: dict[str, Any]) -> None:
    if fields["protocol"] not in PROTOCOLS:
        raise ServiceError("proxy_protocol", "Giao thức proxy chưa hỗ trợ (http, https, socks5).")
    host = fields["host"]
    try:
        ipaddress.ip_address(host)
    except ValueError:
        if not _HOST.match(host):
            raise ServiceError("proxy_host", "Host proxy không hợp lệ.") from None
    if not 1 <= int(fields["port"]) <= 65535:
        raise ServiceError("proxy_port", "Port proxy phải từ 1 đến 65535.")
    if fields.get("exit_policy", "static_ip") not in EXIT_POLICIES:
        raise ServiceError("proxy_exit_policy", "Chính sách IP không hợp lệ.")
    if (fields.get("kind") or "unknown") not in KINDS:
        raise ServiceError("proxy_kind", "Loại proxy phải là datacenter, isp, residential, mobile hoặc unknown.")
    if (fields.get("rotation") or "static") not in ROTATIONS:
        raise ServiceError("proxy_rotation", "Kiểu xoay phải là static, sticky hoặc rotating.")


def display(row: dict[str, Any]) -> str:
    return f"{row['protocol']}://{row['host']}:{row['port']}"


def public(row: dict[str, Any]) -> dict[str, Any]:
    check = None
    if row.get("checked_at"):
        check = {
            "ok": row["check_ok"],
            "exit_ip": str(row["check_ip"]) if row.get("check_ip") else None,
            "country": row.get("check_country"),
            "timezone": row.get("check_timezone"),
            "latency_ms": row.get("check_latency"),
            "error_code": row.get("check_error"),
            "checked_at": row["checked_at"],
        }
    identity = row.get("profile_identity") or {}
    warnings = list(proxy_warnings(row))
    if check and identity:
        warnings += geo_warnings(check.get("country"), check.get("timezone"),
                                 identity.get("timezone"), identity.get("locale"))
    return {
        "id": row["id"],
        "label": row["label"],
        "protocol": row["protocol"],
        "host": row["host"],
        "port": row["port"],
        "display": display(row),
        "username": row["username"],
        "has_password": row["password_secret_id"] is not None,
        "exit_policy": row["exit_policy"],
        "kind": row.get("kind") or "unknown",
        "rotation": row.get("rotation") or "static",
        "provider": row.get("provider") or "",
        "expires_at": row.get("expires_at"),
        "fail_streak": row.get("fail_streak") or 0,
        "expected_country": row["expected_country"],
        "note": row["note"],
        "fixture": row["fixture"],
        "assigned_profile": (
            {"id": row["profile_id"], "name": row["profile_name"], "state": row.get("profile_state")}
            if row.get("profile_id") else None
        ),
        "last_check": check,
        "warnings": warnings,
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def proxy_warnings(row: dict[str, Any]) -> list[dict[str, str]]:
    """What is wrong with the proxy itself (not with the pairing)."""
    out: list[dict[str, str]] = []
    if not row.get("checked_at"):
        out.append({"code": "proxy_never_checked", "message": "Chưa kiểm lần nào."})
    elif not row.get("check_ok"):
        out.append({"code": "proxy_check_failed",
                    "message": f"Kiểm gần nhất lỗi ({row.get('check_error') or 'không rõ'})."})
    if (row.get("fail_streak") or 0) >= 2:
        out.append({"code": "proxy_dead", "message": "Hỏng 2 lần liên tiếp: nên thay."})
    expires = row.get("expires_at")
    if expires is not None:
        from datetime import datetime

        left = (expires - datetime.now(UTC)).days
        if left < 0:
            out.append({"code": "proxy_expired", "message": "Đã hết hạn."})
        elif left <= EXPIRING_DAYS:
            out.append({"code": "proxy_expiring", "message": f"Còn {left} ngày là hết hạn."})
    return out


def _same_utc_offset(a: str, b: str) -> bool:
    """Two zone names with the same offset right now (Asia/Bangkok vs
    Asia/Ho_Chi_Minh) are not a tell: a site that reads the offset sees one value.
    A GeoIP database naming a neighbouring zone must not raise a false alarm."""
    try:
        from datetime import datetime
        from zoneinfo import ZoneInfo

        now = datetime.now(ZoneInfo("UTC"))
        return now.astimezone(ZoneInfo(a)).utcoffset() == now.astimezone(ZoneInfo(b)).utcoffset()
    except Exception:  # noqa: BLE001 - unknown zone: fall back to the string comparison above
        return False


def geo_warnings(country: str | None, proxy_timezone: str | None, profile_timezone: str | None,
                 locale: str | None) -> list[dict[str, str]]:
    """The three cheap tells a site compares on the first page: exit country vs
    the profile's timezone, vs its language, vs the locale's region."""
    out: list[dict[str, str]] = []
    if not country:
        return out
    if profile_timezone and proxy_timezone and profile_timezone != proxy_timezone \
            and not _same_utc_offset(profile_timezone, proxy_timezone):
        out.append({"code": "proxy_timezone_mismatch",
                    "message": f"IP thoát ở múi giờ {proxy_timezone}, profile khai {profile_timezone}."})
    locale = locale or ""
    language, _, region = locale.partition("-")
    expected_lang = _LANG_BY_COUNTRY.get(country.upper())
    if expected_lang and language and language != expected_lang:
        out.append({"code": "proxy_language_mismatch",
                    "message": f"Proxy ở {country} nhưng profile khai ngôn ngữ {locale}."})
    if region and len(region) == 2 and region.upper() != country.upper() and expected_lang:
        out.append({"code": "proxy_region_mismatch",
                    "message": f"Profile khai vùng {region.upper()}, proxy thoát ở {country.upper()}."})
    return out


_SELECT = """
SELECT x.*, bp.id AS profile_id, bp.name AS profile_name, bp.identity_request AS profile_identity,
       bp.lifecycle_state AS profile_state,
       c.ok AS check_ok, c.exit_ip AS check_ip, c.country AS check_country, c.timezone AS check_timezone,
       c.latency_ms AS check_latency, c.error_code AS check_error, c.checked_at
FROM proxy x
LEFT JOIN browser_profile bp ON bp.proxy_id = x.id AND bp.deleted_at IS NULL
LEFT JOIN LATERAL (SELECT * FROM proxy_check pc WHERE pc.proxy_id = x.id ORDER BY checked_at DESC LIMIT 1) c ON true
"""


def get(conn: psycopg.Connection, ctx: Ctx, proxy_id: UUID) -> dict[str, Any]:
    row = conn.execute(_SELECT + " WHERE x.id = %s AND x.workspace_id = %s AND x.deleted_at IS NULL",
                       (proxy_id, ctx.workspace_id)).fetchone()
    if row is None:
        raise NotFound("proxy_not_found", "Không tìm thấy proxy.")
    if not ctx.is_admin and row["created_by"] != ctx.operator_id:
        if row["profile_id"] is not None:
            rbac.effective(conn, ctx, row["profile_id"])
    return public(row)


def list_proxies(conn: psycopg.Connection, ctx: Ctx, *, q: str | None = None, assigned: bool | None = None,
                 page: int = 1, page_size: int = 50) -> dict[str, Any]:
    page_size = max(1, min(page_size, 100))
    where = ["x.workspace_id = %(ws)s", "x.deleted_at IS NULL"]
    params: dict[str, Any] = {"ws": ctx.workspace_id}
    if not ctx.is_admin:
        where.append("(x.created_by = %(op)s OR bp.id IS NULL OR bp.assignee_id = %(op)s OR bp.created_by = %(op)s)")
        params["op"] = ctx.operator_id
    if q:
        where.append("(x.label ILIKE %(q)s OR x.host ILIKE %(q)s)")
        params["q"] = f"%{q}%"
    if assigned is True:
        where.append("bp.id IS NOT NULL")
    elif assigned is False:
        where.append("bp.id IS NULL")
    clause = " WHERE " + " AND ".join(where)
    total = conn.execute(
        "SELECT count(*) AS n FROM proxy x LEFT JOIN browser_profile bp ON bp.proxy_id = x.id AND bp.deleted_at IS NULL"
        + clause, params).fetchone()["n"]
    params.update(limit=page_size, offset=(max(page, 1) - 1) * page_size)
    rows = conn.execute(_SELECT + clause + " ORDER BY x.label, x.id LIMIT %(limit)s OFFSET %(offset)s", params).fetchall()
    return {"items": [public(r) for r in rows], "total": total, "page": page, "page_size": page_size}


def create(conn: psycopg.Connection, ctx: Ctx, data: dict[str, Any]) -> dict[str, Any]:
    fields = parse_proxy_text(data["text"]) if data.get("text") else {
        k: data.get(k) for k in ("protocol", "host", "port", "username", "password")
    }
    fields["exit_policy"] = data.get("exit_policy") or "static_ip"
    fields["kind"] = data.get("kind") or "unknown"
    fields["rotation"] = data.get("rotation") or "static"
    _validate(fields)
    dup = conn.execute(
        """SELECT id, label FROM proxy WHERE workspace_id = %s AND deleted_at IS NULL AND protocol = %s
           AND lower(host) = lower(%s) AND port = %s AND coalesce(username, '') = coalesce(%s, '')""",
        (ctx.workspace_id, fields["protocol"], fields["host"], fields["port"], fields["username"]),
    ).fetchone()
    if dup:
        raise Conflict("proxy_duplicate", f"Proxy này đã có trong hệ thống ({dup['label']}).",
                       action="open_existing", existing_id=str(dup["id"]))
    secret_id = None
    if fields.get("password"):
        secret_id = store_secret(conn, ctx.workspace_id, "proxy_password", fields["password"])
    label = (data.get("label") or "").strip() or f"{fields['host']}:{fields['port']}"
    row = conn.execute(
        """INSERT INTO proxy (workspace_id, label, protocol, host, port, username, password_secret_id,
                              exit_policy, kind, rotation, provider, expires_at, expected_country, note, created_by)
           VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s) RETURNING id""",
        (ctx.workspace_id, label[:120], fields["protocol"], fields["host"], int(fields["port"]),
         fields.get("username"), secret_id, fields["exit_policy"], fields["kind"], fields["rotation"],
         (data.get("provider") or "")[:80], data.get("expires_at"),
         (data.get("expected_country") or None), (data.get("note") or "")[:2000], ctx.operator_id),
    ).fetchone()
    audit(conn, ctx, "proxy.create", target_kind="proxy", target_id=row["id"],
          details={"display": f"{fields['protocol']}://{fields['host']}:{fields['port']}",
                   "has_password": secret_id is not None})
    return get(conn, ctx, row["id"])


def update(conn: psycopg.Connection, ctx: Ctx, proxy_id: UUID, data: dict[str, Any]) -> dict[str, Any]:
    row = conn.execute("SELECT * FROM proxy WHERE id = %s AND workspace_id = %s AND deleted_at IS NULL FOR UPDATE",
                       (proxy_id, ctx.workspace_id)).fetchone()
    if row is None:
        raise NotFound("proxy_not_found", "Không tìm thấy proxy.")
    if not ctx.is_admin and row["created_by"] != ctx.operator_id:
        rbac.require_admin(ctx)
    changes: dict[str, Any] = {}
    for key in ("label", "exit_policy", "expected_country", "note", "kind", "rotation", "provider", "expires_at"):
        if key in data and data[key] is not None:
            changes[key] = data[key]
    if "exit_policy" in changes and changes["exit_policy"] not in EXIT_POLICIES:
        raise ServiceError("proxy_exit_policy", "Chính sách IP không hợp lệ.")
    if "kind" in changes and changes["kind"] not in KINDS:
        raise ServiceError("proxy_kind", "Loại proxy không hợp lệ.")
    if "rotation" in changes and changes["rotation"] not in ROTATIONS:
        raise ServiceError("proxy_rotation", "Kiểu xoay không hợp lệ.")
    if data.get("password") is not None:
        new_secret = store_secret(conn, ctx.workspace_id, "proxy_password", data["password"]) if data["password"] else None
        changes["password_secret_id"] = new_secret
        if row["password_secret_id"]:
            conn.execute("UPDATE proxy SET password_secret_id = NULL WHERE id = %s", (proxy_id,))
            delete_secret(conn, row["password_secret_id"])
    if changes:
        sets = ", ".join(f"{k} = %({k})s" for k in changes)
        conn.execute(f"UPDATE proxy SET {sets}, updated_at = now() WHERE id = %(id)s", {**changes, "id": proxy_id})
        audit(conn, ctx, "proxy.update", target_kind="proxy", target_id=proxy_id,
              details={"fields": sorted(k if k != "password_secret_id" else "password" for k in changes)})
    return get(conn, ctx, proxy_id)


def delete(conn: psycopg.Connection, ctx: Ctx, proxy_id: UUID) -> None:
    row = conn.execute("SELECT * FROM proxy WHERE id = %s AND workspace_id = %s AND deleted_at IS NULL FOR UPDATE",
                       (proxy_id, ctx.workspace_id)).fetchone()
    if row is None:
        raise NotFound("proxy_not_found", "Không tìm thấy proxy.")
    if not ctx.is_admin and row["created_by"] != ctx.operator_id:
        rbac.require_admin(ctx)
    used = conn.execute("SELECT id, name FROM browser_profile WHERE proxy_id = %s AND deleted_at IS NULL",
                        (proxy_id,)).fetchone()
    if used:
        raise Conflict("proxy_in_use", f"Proxy đang gắn với profile {used['name']}. Gỡ khỏi profile trước.",
                       action="unassign")
    conn.execute("UPDATE proxy SET deleted_at = now() WHERE id = %s", (proxy_id,))
    audit(conn, ctx, "proxy.delete", target_kind="proxy", target_id=proxy_id)


def runtime_config(conn: psycopg.Connection, proxy_id: UUID) -> ProxyConfig:
    """The proxy with its password, for a runtime that holds a valid grant only."""
    row = conn.execute("SELECT * FROM proxy WHERE id = %s AND deleted_at IS NULL", (proxy_id,)).fetchone()
    if row is None:
        raise NotFound("proxy_not_found", "Không tìm thấy proxy.")
    password = read_secret(conn, row["password_secret_id"], "proxy_password") if row["password_secret_id"] else None
    return ProxyConfig(row["protocol"], row["host"], row["port"], row["username"], password)


# --- P1: bulk import --------------------------------------------------------

def _redact_proxy_line(text: str) -> str:
    """Strip credentials from a raw proxy line so passwords are never echoed."""
    s = text.strip()
    if "://" in s:
        scheme, _, rest = s.partition("://")
        if "@" in rest:
            return f"{scheme}://{rest.rsplit('@', 1)[1]}"
        return s
    parts = s.split(":")
    if len(parts) == 4:
        return f"{parts[0]}:{parts[1]}"
    return s


def create_bulk(conn: psycopg.Connection, ctx: Ctx, data: dict[str, Any]) -> dict[str, Any]:
    """Paste a vendor list. Each line is parsed and created on its own: one bad
    line never loses the other 99. `provider`, `kind`, `rotation`, the expiry and
    the country apply to every line that does not carry its own.

    Every created row goes through `create`, so the duplicate rule, the vault and
    the audit are exactly the same as for a single proxy."""
    lines = data.get("lines")
    if isinstance(lines, str):
        lines = lines.splitlines()
    lines = [line for line in (lines or []) if (line or "").strip()]
    if not 1 <= len(lines) <= MAX_BULK:
        raise ServiceError("proxy_bulk_size", f"Mỗi lần nhập từ 1 đến {MAX_BULK} proxy.")
    prefix = (data.get("label_prefix") or "").strip()
    shared = {k: data[k] for k in ("provider", "kind", "rotation", "expected_country", "exit_policy",
                                   "note", "expires_at") if data.get(k)}
    items: list[dict[str, Any]] = []
    for number, line in enumerate(lines, 1):
        text = line.strip()
        body = {**shared, "text": text}
        if prefix:
            body["label"] = f"{prefix}-{number:03d}"
        redacted = _redact_proxy_line(text)
        try:
            row = create(conn, ctx, body)
            items.append({"line": number, "text": redacted, "ok": True, "proxy": row, "error": None})
        except ServiceError as exc:
            items.append({"line": number, "text": redacted, "ok": False, "proxy": None,
                          "error": {"code": exc.code, "message": exc.message}})
    created = sum(1 for i in items if i["ok"])
    return {"items": items, "created": created, "failed": len(items) - created}


# --- P1: a check that really ran -------------------------------------------

def _insert_check(conn: psycopg.Connection, proxy_id: UUID, result: dict[str, Any], ctx: Ctx) -> None:
    conn.execute(
        """INSERT INTO proxy_check (proxy_id, via, ok, exit_ip, country, timezone, latency_ms, error_code,
                                    details, checked_by)
           VALUES (%s, 'manual', %s, %s, %s, %s, %s, %s, %s, %s)""",
        (proxy_id, bool(result.get("ok")), result.get("exit_ip") or None, result.get("country") or None,
         result.get("timezone") or None, result.get("latency_ms"), result.get("error_code"),
         Jsonb(result.get("details") or {}), ctx.operator_id),
    )
    if result.get("ok"):
        # The first real country a proxy shows becomes its expected country, so the
        # next profile created from this proxy already matches its geo.
        conn.execute("""UPDATE proxy SET fail_streak = 0,
                               expected_country = coalesce(expected_country, %s), updated_at = now()
                        WHERE id = %s""", (result.get("country") or None, proxy_id))
    else:
        conn.execute("UPDATE proxy SET fail_streak = fail_streak + 1, updated_at = now() WHERE id = %s", (proxy_id,))


def check(conn: psycopg.Connection, ctx: Ctx, proxy_id: UUID, *, probe: Any = None) -> dict[str, Any]:
    """Measure one proxy through itself and keep the result in `proxy_check`.
    A dead proxy is a normal answer, not an exception."""
    row = conn.execute(
        """SELECT x.id, x.created_by, bp.id AS profile_id
           FROM proxy x
           LEFT JOIN browser_profile bp ON bp.proxy_id = x.id AND bp.deleted_at IS NULL
           WHERE x.id = %s AND x.workspace_id = %s AND x.deleted_at IS NULL""",
        (proxy_id, ctx.workspace_id),
    ).fetchone()
    if row is None:
        raise NotFound("proxy_not_found", "Không tìm thấy proxy.")
    if not ctx.is_admin:
        allowed = (
            row["profile_id"] is None
            or row["created_by"] == ctx.operator_id
            or rbac.is_self_owned(conn, ctx, row["profile_id"])
        )
        if not allowed:
            rbac.require_admin(ctx)
    cfg = runtime_config(conn, proxy_id)
    result = (probe or proxy_probe.probe)(cfg.scheme, cfg.host, cfg.port, cfg.username, cfg.password)
    _insert_check(conn, proxy_id, result, ctx)
    audit(conn, ctx, "proxy.check", target_kind="proxy", target_id=proxy_id,
          details={"ok": bool(result.get("ok")), "country": result.get("country"),
                   "exit_ip": result.get("exit_ip"), "latency_ms": result.get("latency_ms"),
                   "error_code": result.get("error_code")})
    return {"proxy": get(conn, ctx, proxy_id), "check": result,
            "message": proxy_probe.summarise(result)}


def probe_text(ctx: Ctx, text: str, *, probe: Any = None) -> dict[str, Any]:
    """Check a pasted proxy line without saving it: exit IP, country, timezone, latency.
    Nothing is stored; the answer never contains the username or password."""
    fields = parse_proxy_text(text)
    _validate({**fields, "exit_policy": "static_ip"})
    result = (probe or proxy_probe.probe)(fields["protocol"], fields["host"], fields["port"],
                                          fields["username"], fields["password"])
    return {"check": result, "message": proxy_probe.summarise(result)}


def check_many(conn: psycopg.Connection, ctx: Ctx, proxy_ids: list[UUID], *, probe: Any = None) -> dict[str, Any]:
    """Check up to 50 in one call. The probes run in parallel (they are network
    waits); the results are written in this one transaction, in order."""
    ids = list(dict.fromkeys(proxy_ids))[:50]
    if not ids:
        raise ServiceError("proxy_check_empty", "Chọn ít nhất một proxy để kiểm.")
    configs = {}
    for proxy_id in ids:
        if ctx.is_admin:
            r = conn.execute("SELECT id FROM proxy WHERE id = %s AND workspace_id = %s AND deleted_at IS NULL",
                             (proxy_id, ctx.workspace_id)).fetchone()
        else:
            r = conn.execute(
                """SELECT x.id FROM proxy x
                   LEFT JOIN browser_profile bp ON bp.proxy_id = x.id AND bp.deleted_at IS NULL
                   WHERE x.id = %s AND x.workspace_id = %s AND x.deleted_at IS NULL
                     AND (x.created_by = %s OR bp.id IS NULL OR bp.assignee_id = %s)""",
                (proxy_id, ctx.workspace_id, ctx.operator_id, ctx.operator_id),
            ).fetchone()
        if r is not None:
            configs[proxy_id] = runtime_config(conn, proxy_id)
    run = probe or proxy_probe.probe
    results: dict[UUID, dict[str, Any]] = {}
    from concurrent.futures import ThreadPoolExecutor

    def one(cfg: Any) -> dict[str, Any]:
        return run(cfg.scheme, cfg.host, cfg.port, cfg.username, cfg.password)

    with ThreadPoolExecutor(max_workers=min(8, len(configs) or 1)) as pool:
        for proxy_id, result in zip(configs, pool.map(one, configs.values()), strict=True):
            results[proxy_id] = result
    items = []
    for proxy_id in ids:
        if proxy_id not in configs:
            items.append({"id": str(proxy_id), "ok": False, "error": "không tìm thấy proxy"})
            continue
        _insert_check(conn, proxy_id, results[proxy_id], ctx)
        items.append({"id": str(proxy_id), "ok": bool(results[proxy_id].get("ok")),
                      "message": proxy_probe.summarise(results[proxy_id])})
    audit(conn, ctx, "proxy.check_bulk", details={"count": len(items),
                                                  "ok": sum(1 for i in items if i["ok"])})
    return {"items": items}


# --- P1: hand proxies to profiles ------------------------------------------

_OPEN_STATES = ("starting", "running", "closing")


def country_from_locale(locale: str | None) -> str | None:
    """`vi-VN` -> `VN`: the country a profile claims to be in, for pairing it with
    a proxy from that country."""
    _, _, region = (locale or "").partition("-")
    return region.upper() if len(region) == 2 and region.isalpha() else None


def _free_proxy(conn: psycopg.Connection, workspace_id: UUID, *, country: str | None = None,
                exclude: set[UUID] | None = None) -> dict[str, Any] | None:
    """A live proxy no profile holds. Random on purpose: the point is not to hand
    the next account the next row in the file, which is what a vendor list looks
    like when it leaves the shop. A country match is preferred, never required —
    the profile's geo warning reports the mismatch instead of hiding it."""
    base = ["""SELECT x.id, x.label, x.expected_country FROM proxy x
               LEFT JOIN browser_profile bp ON bp.proxy_id = x.id AND bp.deleted_at IS NULL
               WHERE x.workspace_id = %(ws)s AND x.deleted_at IS NULL AND bp.id IS NULL"""]
    params: dict[str, Any] = {"ws": workspace_id}
    if exclude:
        base.append("AND NOT (x.id = ANY(%(exclude)s))")
        params["exclude"] = list(exclude)
    if country:
        row = conn.execute(" ".join(base + ["AND x.expected_country = %(country)s",
                                            "ORDER BY random() LIMIT 1 FOR UPDATE OF x SKIP LOCKED"]),
                           {**params, "country": country.upper()}).fetchone()
        if row is not None:
            return row
    return conn.execute(" ".join(base + ["ORDER BY random() LIMIT 1 FOR UPDATE OF x SKIP LOCKED"]), params).fetchone()


def assign(conn: psycopg.Connection, ctx: Ctx, data: dict[str, Any]) -> dict[str, Any]:
    """Give proxies to profiles, one proxy per profile (DB-enforced).

    `proxy_ids` absent: hand out free proxies at random (optionally only those
    whose country matches the profile's). Present: use them in the order given.
    A profile that is open is skipped, never repointed under a live session.
    """
    profile_ids = [UUID(str(p)) for p in (data.get("profile_ids") or [])]
    if not profile_ids:
        raise ServiceError("proxy_assign_empty", "Chọn ít nhất một profile.")
    if len(profile_ids) > MAX_BULK:
        raise ServiceError("proxy_assign_size", f"Mỗi lần gán tối đa {MAX_BULK} profile.")
    pool = [UUID(str(p)) for p in (data.get("proxy_ids") or [])]
    use_country = bool(data.get("prefer_country", True))
    items: list[dict[str, Any]] = []
    used: set[UUID] = set()
    for profile_id in profile_ids:
        profile = conn.execute(
            """SELECT id, name, lifecycle_state, proxy_id, allow_direct_egress, identity_request FROM browser_profile
               WHERE id = %s AND workspace_id = %s AND deleted_at IS NULL FOR UPDATE""",
            (profile_id, ctx.workspace_id)).fetchone()
        if profile is None:
            items.append({"profile_id": str(profile_id), "ok": False, "error": "không tìm thấy profile"})
            continue
        if not ctx.is_admin and not rbac.is_self_owned(conn, ctx, profile_id):
            items.append({"profile_id": str(profile_id), "profile": profile["name"], "ok": False,
                          "error": "không có quyền đổi proxy profile này"})
            continue
        if profile["lifecycle_state"] in _OPEN_STATES:
            items.append({"profile_id": str(profile_id), "profile": profile["name"], "ok": False,
                          "error": "profile đang mở; đóng rồi mới đổi proxy"})
            continue
        if profile.get("allow_direct_egress"):
            items.append({"profile_id": str(profile_id), "profile": profile["name"], "ok": False,
                          "error": "profile đang bật ra mạng trực tiếp; tắt chế độ trực tiếp trước khi gán proxy"})
            continue
        chosen = None
        while pool:
            candidate = pool.pop(0)
            row = conn.execute("""SELECT id, label FROM proxy WHERE id = %s AND workspace_id = %s
                                  AND deleted_at IS NULL""", (candidate, ctx.workspace_id)).fetchone()
            if row is None:
                continue
            held = conn.execute("""SELECT 1 FROM browser_profile WHERE proxy_id = %s AND deleted_at IS NULL
                                   AND id <> %s""", (candidate, profile_id)).fetchone()
            if held is None:
                chosen = row
                break
        if chosen is None:
            country = country_from_locale((profile["identity_request"] or {}).get("locale"))
            chosen = _free_proxy(conn, ctx.workspace_id, country=country if use_country else None, exclude=used)
        if chosen is None:
            items.append({"profile_id": str(profile_id), "profile": profile["name"], "ok": False,
                          "error": "hết proxy trống"})
            continue
        used.add(chosen["id"])
        conn.execute("UPDATE browser_profile SET proxy_id = %s, updated_at = now() WHERE id = %s",
                     (chosen["id"], profile_id))
        if profile["lifecycle_state"] == "binding_conflict":
            from ..coordinator import core as coordinator_core

            coordinator_core.recompute_state(conn, profile_id)
        from . import profiles as profiles_service

        profiles_service.sync_location_from_proxy(conn, ctx, profile_id, chosen["id"])
        audit(conn, ctx, "proxy.assign", target_kind="profile", target_id=profile_id, profile_id=profile_id,
              details={"proxy_id": str(chosen["id"]), "proxy": chosen["label"],
                       "previous": str(profile["proxy_id"]) if profile["proxy_id"] else None})
        items.append({"profile_id": str(profile_id), "profile": profile["name"], "ok": True,
                      "proxy": {"id": str(chosen["id"]), "label": chosen["label"]}})
    return {"items": items, "assigned": sum(1 for i in items if i["ok"])}


def replace_for_profile(conn: psycopg.Connection, ctx: Ctx, profile_id: UUID, data: dict[str, Any]) -> dict[str, Any]:
    """Swap the proxy of a closed profile, with an audit entry that says what it
    costs: the new IP may make the platform ask for a verification. Never called
    on an open profile, never to dodge a check (docs/HANDOFF.md §7)."""
    rbac.require_admin_or_self_owned(conn, ctx, profile_id)
    profile = conn.execute(
        """SELECT id, name, lifecycle_state, proxy_id, allow_direct_egress, identity_request FROM browser_profile
           WHERE id = %s AND workspace_id = %s AND deleted_at IS NULL FOR UPDATE""",
        (profile_id, ctx.workspace_id)).fetchone()
    if profile is None:
        raise NotFound("profile_not_found", "Không tìm thấy profile.")
    if profile["lifecycle_state"] in _OPEN_STATES:
        raise Conflict("profile_open", "Profile đang mở. Đóng profile rồi mới đổi proxy.",
                       action="close_first")
    if profile.get("allow_direct_egress"):
        raise ServiceError("direct_egress_with_proxy",
                           "Profile đang bật “Cho phép ra mạng trực tiếp”. Tắt chế độ trực tiếp trước khi gắn proxy.")
    new_id = data.get("proxy_id")
    if new_id:
        new_id = UUID(str(new_id))
        row = conn.execute("""SELECT id, label FROM proxy WHERE id = %s AND workspace_id = %s
                              AND deleted_at IS NULL""", (new_id, ctx.workspace_id)).fetchone()
        if row is None:
            raise NotFound("proxy_not_found", "Không tìm thấy proxy.")
        held = conn.execute("SELECT 1 FROM browser_profile WHERE proxy_id = %s AND deleted_at IS NULL AND id <> %s",
                            (new_id, profile_id)).fetchone()
        if held:
            raise Conflict("proxy_in_use", "Proxy đã gắn với profile khác.", action="choose_other_proxy")
    else:
        country = country_from_locale((profile["identity_request"] or {}).get("locale"))
        row = _free_proxy(conn, ctx.workspace_id, country=country)
        if row is None:
            raise Conflict("proxy_none_free", "Không còn proxy trống để thay.", action="import_proxy")
        new_id = row["id"]
    conn.execute("UPDATE browser_profile SET proxy_id = %s, updated_at = now() WHERE id = %s", (new_id, profile_id))
    if profile["lifecycle_state"] == "binding_conflict":
        from ..coordinator import core as coordinator_core

        coordinator_core.recompute_state(conn, profile_id)
    from . import profiles as profiles_service

    profiles_service.sync_location_from_proxy(conn, ctx, profile_id, new_id)
    audit(conn, ctx, "proxy.replace", target_kind="profile", target_id=profile_id, profile_id=profile_id,
          details={"proxy": row["label"], "proxy_id": str(new_id),
                   "previous": str(profile["proxy_id"]) if profile["proxy_id"] else None,
                   "warning": "đổi IP có thể khiến nền tảng yêu cầu xác minh"})
    return profiles_service.get(conn, ctx, profile_id)


def unassign_profile(conn: psycopg.Connection, ctx: Ctx, profile_id: UUID) -> dict[str, Any]:
    rbac.require_admin_or_self_owned(conn, ctx, profile_id)
    profile = conn.execute("""SELECT id, name, lifecycle_state, proxy_id FROM browser_profile
                              WHERE id = %s AND workspace_id = %s AND deleted_at IS NULL FOR UPDATE""",
                           (profile_id, ctx.workspace_id)).fetchone()
    if profile is None:
        raise NotFound("profile_not_found", "Không tìm thấy profile.")
    if profile["lifecycle_state"] in _OPEN_STATES:
        raise Conflict("profile_open", "Profile đang mở. Đóng profile rồi mới gỡ proxy.", action="close_first")
    conn.execute("UPDATE browser_profile SET proxy_id = NULL, updated_at = now() WHERE id = %s", (profile_id,))
    audit(conn, ctx, "proxy.unassign", target_kind="profile", target_id=profile_id, profile_id=profile_id,
          details={"previous": str(profile["proxy_id"]) if profile["proxy_id"] else None})
    from . import profiles as profiles_service

    return profiles_service.get(conn, ctx, profile_id)
