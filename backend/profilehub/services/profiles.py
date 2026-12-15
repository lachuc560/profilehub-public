"""Profiles: server-side list/filter/sort/paging with a ready-made summary per
row, creation (held by its `initial` operation until r0), edits and trash.

The engine is fixed at creation and never changes (ADR-004, DB trigger).
Runtime actions (open/close, queue, holder) live in services/runtimes.py and
coordinator/placement.py (M2-2).
"""

from __future__ import annotations

import hashlib
import json
import re
import zoneinfo
from typing import Any
from uuid import UUID

import psycopg
from psycopg.types.json import Jsonb

from .. import engines
from ..coordinator.placement import max_cpu_count
from ..engines import ENGINE_LABELS, devices
from ..engines.contract import Identity
from ..engines.location import patch_identity_location
from . import fingerprints, presets, proxies, rbac
from .common import Conflict, Ctx, NotFound, ServiceError, audit

TARGET_OS = ("windows", "macos", "linux")
_LOCALE = re.compile(r"^[a-z]{2,3}(-[A-Z][a-z]{3})?-([A-Z]{2}|\d{3})$")
SORTS = {
    "name": "lower(p.name) ASC, p.id",
    "-name": "lower(p.name) DESC, p.id",
    "updated": "p.updated_at ASC, p.id",
    "-updated": "p.updated_at DESC, p.id",
    "last_commit": "p.last_commit_at ASC NULLS FIRST, p.id",
    "-last_commit": "p.last_commit_at DESC NULLS LAST, p.id",
    "state": "p.lifecycle_state ASC, lower(p.name), p.id",
    "engine": "p.engine ASC, lower(p.name), p.id",
    "created": "p.created_at ASC, p.id",
    "-created": "p.created_at DESC, p.id",
}
STATES = (
    "maintenance", "ready", "starting", "running", "closing", "recovery_required",
    "sync_error", "conflict", "binding_conflict", "runtime_incompatible",
)
MAX_PAGE_SIZE = 100

_SELECT = """
SELECT p.*, g.name AS group_name, a.name AS assignee_name,
       x.label AS proxy_label, x.protocol AS proxy_protocol, x.host AS proxy_host, x.port AS proxy_port,
       x.expected_country AS proxy_country, x.exit_policy AS proxy_exit_policy, x.kind AS proxy_kind,
       x.expires_at AS proxy_expires_at,
       pc.ok AS proxy_check_ok, pc.checked_at AS proxy_checked_at, pc.country AS proxy_check_country,
       pc.timezone AS proxy_check_timezone, pc.exit_ip AS proxy_check_ip,
       acc.accounts AS accounts,
       eb.readiness AS engine_readiness, eb.browser_version AS engine_browser_version,
       rt.requested_by AS holder_id, rt.holder_name,
       hw.host_os AS home_host_os, hw.owner_operator_id AS home_owner_id, ho.name AS home_owner_name
FROM browser_profile p
LEFT JOIN profile_group g ON g.id = p.group_id
LEFT JOIN worker hw ON hw.id = p.home_worker_id
LEFT JOIN operator ho ON ho.id = hw.owner_operator_id
LEFT JOIN operator a ON a.id = p.assignee_id
LEFT JOIN proxy x ON x.id = p.proxy_id
LEFT JOIN LATERAL (SELECT c.ok, c.checked_at, c.country, c.timezone, c.exit_ip FROM proxy_check c
                   WHERE c.proxy_id = x.id ORDER BY c.checked_at DESC LIMIT 1) pc ON true
LEFT JOIN LATERAL (
    SELECT coalesce(json_agg(json_build_object('id', r.id, 'platform', r.platform, 'handle', r.handle,
                                               'login_state', ls.state) ORDER BY r.platform), '[]'::json) AS accounts
    FROM account_ref r LEFT JOIN login_status ls ON ls.profile_id = r.profile_id AND ls.platform = r.platform
    WHERE r.profile_id = p.id AND r.unbound_at IS NULL) acc ON true
JOIN engine_build eb ON eb.id = p.engine_build_id
LEFT JOIN LATERAL (SELECT r.requested_by, o.name AS holder_name FROM runtime r
                   LEFT JOIN operator o ON o.id = r.requested_by
                   WHERE r.profile_id = p.id AND r.stop_confirmed_at IS NULL) rt ON true
"""

# Quick views (Multilogin-style smart folders). Each is a SQL predicate on p.
ATTENTION_STATES = ("recovery_required", "sync_error", "conflict", "binding_conflict", "runtime_incompatible")
VIEWS = {
    "all": "true",
    "mine": "p.assignee_id = %(op)s",
    "running": "p.lifecycle_state IN ('starting', 'running', 'closing')",
    "attention": (
        "(p.lifecycle_state IN ('recovery_required', 'sync_error', 'conflict', 'binding_conflict',"
        " 'runtime_incompatible') OR EXISTS (SELECT 1 FROM login_status ls WHERE ls.profile_id = p.id"
        " AND ls.state IN ('needs_relogin', 'locked_or_restricted')))"
    ),
    "initializing": "p.lifecycle_state = 'maintenance'",
    # A profile that goes out directly on purpose (allow_direct_egress) is complete, not "missing" a proxy.
    "no_proxy": "(p.proxy_id IS NULL AND NOT p.allow_direct_egress)",
    "needs_login": (
        "EXISTS (SELECT 1 FROM account_ref r LEFT JOIN login_status ls ON ls.profile_id = r.profile_id"
        " AND ls.platform = r.platform WHERE r.profile_id = p.id AND r.unbound_at IS NULL"
        " AND (ls.state IS NULL OR ls.state IN ('not_logged_in', 'needs_relogin')))"
    ),
}


def summary(row: dict[str, Any], perms: dict[str, bool] | None = None, *, ctx: Ctx | None = None) -> dict[str, Any]:
    proxy = None
    if row.get("proxy_id"):
        proxy = {
            "id": row["proxy_id"],
            "label": row["proxy_label"],
            "display": f"{row['proxy_protocol']}://{row['proxy_host']}:{row['proxy_port']}",
            "protocol": row["proxy_protocol"],
            "country": row["proxy_country"],
            "kind": row.get("proxy_kind"),
            "expires_at": row.get("proxy_expires_at"),
            "exit_policy": row["proxy_exit_policy"],
            # Only a check that really ran (services/proxy_probe.py).
            "last_check": (
                {"ok": row["proxy_check_ok"], "at": row["proxy_checked_at"], "country": row["proxy_check_country"],
                 "timezone": row.get("proxy_check_timezone"),
                 "exit_ip": str(row["proxy_check_ip"]) if row.get("proxy_check_ip") else None}
                if row.get("proxy_checked_at") else None
            ),
            # Exit country vs the timezone / language this profile presents (P1).
            "warnings": (
                proxies.geo_warnings(row["proxy_check_country"], row.get("proxy_check_timezone"),
                                     (row.get("identity_request") or {}).get("timezone"),
                                     (row.get("identity_request") or {}).get("locale"))
                if row.get("proxy_checked_at") else []
            ),
        }
    return {
        "id": row["id"],
        "name": row["name"],
        # No proxy, on purpose: the launch goes straight to the network (migration 0017).
        "allow_direct_egress": bool(row.get("allow_direct_egress")),
        # Desktop profile that follows the person between machines (migration 0018).
        "roaming": bool(row.get("roaming")),
        # Escape hatch: open a ShardX profile on a host whose OS is not the persona's.
        # Off by default — it changes the engine build the account sees (migration 0020).
        "allow_host_drift": bool(row.get("allow_host_drift")),
        "engine": row["engine"],
        "engine_label": ENGINE_LABELS[row["engine"]],
        "engine_build_id": row["engine_build_id"],
        "engine_readiness": row["engine_readiness"],
        "target_os": row["target_os"],
        "group": {"id": row["group_id"], "name": row["group_name"]} if row["group_id"] else None,
        "tags": row["tags"],
        "note": row["note"],
        "start_urls": row["start_urls"],
        # ADR-006: where the browser runs. A desktop profile opens only on its home machine.
        "runtime_mode": row["runtime_mode"],
        "home_machine": ({"id": row["home_worker_id"], "host_os": row["home_host_os"],
                          "owner": {"id": row["home_owner_id"], "name": row["home_owner_name"]}}
                         if row["home_worker_id"] else None),
        "assignee": {"id": row["assignee_id"], "name": row["assignee_name"]} if row["assignee_id"] else None,
        "proxy": proxy,
        # The persona's noise seed and the specs it presents (services/fingerprints.py).
        "fingerprint": fingerprints.public(row),
        "accounts": row.get("accounts") or [],
        "state": row["lifecycle_state"],
        "pending_operation": row["pending_operation"],
        "state_reason": row["state_reason"],
        "head_rev": row["head_session_rev"],
        "last_commit_at": row["last_commit_at"],
        # The person whose open started the live runtime (runtime.requested_by).
        "holder": {"id": row["holder_id"], "name": row["holder_name"]} if row.get("holder_id") else None,
        "fixture": row["fixture"],
        "identity_version": row["current_identity_version"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
        "deleted_at": row["deleted_at"],
        "permissions": perms,
        "self_owned": bool(
            ctx is not None
            and not ctx.is_admin
            and row.get("created_by") == ctx.operator_id
            and row.get("assignee_id") == ctx.operator_id
        ),
    }


def list_profiles(
    conn: psycopg.Connection,
    ctx: Ctx,
    *,
    q: str | None = None,
    engine: str | None = None,
    group_id: UUID | None = None,
    ungrouped: bool = False,
    state: str | None = None,
    assignee_id: UUID | None = None,
    tag: str | None = None,
    view: str = "all",
    platform: str | None = None,
    target_os: str | None = None,
    trash: bool = False,
    sort: str = "name",
    page: int = 1,
    page_size: int = 50,
) -> dict[str, Any]:
    page_size = max(1, min(int(page_size), MAX_PAGE_SIZE))
    page = max(1, int(page))
    order = SORTS.get(sort)
    if order is None:
        raise ServiceError("bad_sort", "Kiểu sắp xếp không hợp lệ.")
    where = ["p.workspace_id = %(ws)s", "p.deleted_at IS NOT NULL" if trash else "p.deleted_at IS NULL"]
    params: dict[str, Any] = {"ws": ctx.workspace_id, "op": ctx.operator_id}
    if trash and not ctx.is_admin:
        where.append("(p.created_by = %(op)s AND p.assignee_id = %(op)s)")
    elif not ctx.is_admin:
        where.append(rbac.VISIBLE_SQL)
    if q:
        where.append("(p.name ILIKE %(q)s OR p.id::text = %(qexact)s OR %(qtag)s = ANY(p.tags))")
        params.update(q=f"%{q.strip()}%", qexact=q.strip(), qtag=q.strip())
    if engine:
        where.append("p.engine = %(engine)s")
        params["engine"] = engine
    if ungrouped and group_id:
        raise ServiceError("bad_filter", "Không thể lọc đồng thời một thư mục và chưa xếp thư mục.")
    if group_id:
        where.append("p.group_id = %(group)s")
        params["group"] = group_id
    elif ungrouped:
        where.append("p.group_id IS NULL")
    if state:
        if state not in STATES:
            raise ServiceError("bad_state", "Trạng thái lọc không hợp lệ.")
        where.append("p.lifecycle_state = %(state)s")
        params["state"] = state
    if assignee_id:
        where.append("p.assignee_id = %(assignee)s")
        params["assignee"] = assignee_id
    if tag:
        where.append("%(tag)s = ANY(p.tags)")
        params["tag"] = tag
    if view not in VIEWS:
        raise ServiceError("bad_view", "Chế độ xem không hợp lệ.")
    if view != "all":
        where.append(VIEWS[view])
    if platform:
        where.append("EXISTS (SELECT 1 FROM account_ref r WHERE r.profile_id = p.id AND r.unbound_at IS NULL"
                     " AND r.platform = %(platform)s)")
        params["platform"] = platform.strip().lower()
    if target_os:
        if target_os not in TARGET_OS:
            raise ServiceError("bad_target_os", "Hệ điều hành lọc không hợp lệ.")
        where.append("p.target_os = %(target_os)s")
        params["target_os"] = target_os
    clause = " WHERE " + " AND ".join(where)
    # Counts per state ignore the state filter itself, so the filter can show them all.
    count_clause = " WHERE " + " AND ".join(w for w in where if w != "p.lifecycle_state = %(state)s")
    total = conn.execute("SELECT count(*) AS n FROM browser_profile p" + clause, params).fetchone()["n"]
    counts = conn.execute(
        "SELECT p.lifecycle_state AS state, count(*) AS n FROM browser_profile p" + count_clause
        + " GROUP BY p.lifecycle_state", params).fetchall()
    params.update(limit=page_size, offset=(page - 1) * page_size)
    rows = conn.execute(_SELECT + clause + f" ORDER BY {order} LIMIT %(limit)s OFFSET %(offset)s", params).fetchall()
    return {
        "items": [summary(r, ctx=ctx) for r in rows],
        "total": total,
        "page": page,
        "page_size": page_size,
        "state_counts": {r["state"]: r["n"] for r in counts},
    }


def get(conn: psycopg.Connection, ctx: Ctx, profile_id: UUID) -> dict[str, Any]:
    eff = rbac.effective(conn, ctx, profile_id)
    row = conn.execute(_SELECT + " WHERE p.id = %s", (profile_id,)).fetchone()
    data = summary(row, eff.as_dict(), ctx=ctx)
    data["identity_request"] = row["identity_request"]
    identity = conn.execute(
        """SELECT version, engine_build_id, target_os, locale, timezone, geolocation, checksum, created_at,
                  payload
           FROM identity_version WHERE profile_id = %s AND is_current""",
        (profile_id,),
    ).fetchone()
    data["identity"] = (
        _identity_summary(
            identity,
            identity_request=row["identity_request"],
            browser_version=row.get("engine_browser_version") or "",
        )
        if identity
        else None
    )
    return data


_NAVIGATOR_PLATFORM = {
    "windows": "Win32",
    "macos": "MacIntel",
    "linux": "Linux x86_64",
}
_FIREFOX_UA_OS = {
    "windows": "Windows NT 10.0; Win64; x64",
    "macos": "Macintosh; Intel Mac OS X 10.15",
    "linux": "X11; Linux x86_64",
}


def _identity_summary(
    row: dict[str, Any],
    *,
    identity_request: dict[str, Any] | None = None,
    browser_version: str = "",
) -> dict[str, Any]:
    payload = row["payload"]
    if "camou_config" in payload:
        c = payload["camou_config"]
        headline = {
            "user_agent": c.get("navigator.userAgent"),
            "platform": c.get("navigator.platform"),
            "screen": f"{c.get('screen.width')}x{c.get('screen.height')}" if c.get("screen.width") else None,
            "cores": c.get("navigator.hardwareConcurrency"),
            "webgl": c.get("webGl:renderer"),
        }
    elif "navigator" in payload:
        n = payload.get("navigator") or {}
        s = payload.get("screen") or {}
        ch = payload.get("client_hints") or {}
        wg = payload.get("webgl") or {}
        headline = {
            "user_agent": n.get("user_agent"),
            "platform": n.get("platform"),
            "screen": f"{s.get('width')}x{s.get('height')}" if s.get("width") else None,
            "cores": n.get("hardware_concurrency"),
            "brand": ch.get("brand_version"),
            "os_version": ch.get("platform_version"),
            "webgl": wg.get("renderer"),
        }
    else:
        p = payload.get("persona") or {}
        s = payload.get("screen") or {}
        dev = (identity_request or {}).get("device") or {}
        target_os = str(p.get("platform") or payload.get("platform") or row.get("target_os") or "").lower()
        brand = p.get("brand") or payload.get("brand")
        platform = p.get("platform") or _NAVIGATOR_PLATFORM.get(target_os, target_os or None)
        cores = p.get("hardware_concurrency") or dev.get("cores")
        ua: str | None = None
        if browser_version and target_os:
            build_id = str(row.get("engine_build_id") or "").lower()
            if "firefox" in build_id:
                major = browser_version.split(".")[0]
                ff_os = _FIREFOX_UA_OS.get(target_os, _FIREFOX_UA_OS["windows"])
                ua = f"Mozilla/5.0 ({ff_os}; rv:{major}.0) Gecko/20100101 Firefox/{major}.0"
            else:
                ua = fingerprints.user_agent(target_os, brand, browser_version)
        headline = {
            "user_agent": ua,
            "platform": platform,
            "screen": f"{s.get('width')}x{s.get('height')}" if s.get("width") else None,
            "cores": cores,
            "brand": brand,
            "os_version": p.get("platform_version"),
        }
    return {
        "version": row["version"],
        "engine_build_id": row["engine_build_id"],
        "target_os": row["target_os"],
        "locale": row["locale"],
        "timezone": row["timezone"],
        "geolocation": row["geolocation"],
        "checksum": row["checksum"],
        "created_at": row["created_at"],
        "headline": headline,
    }


def _check_identity_request(data: dict[str, Any]) -> dict[str, Any]:
    target_os = data.get("target_os")
    if target_os not in TARGET_OS:
        raise ServiceError("bad_target_os", "Hệ điều hành giả lập phải là windows, macos hoặc linux.")
    locale = (data.get("locale") or "").strip()
    if not _LOCALE.match(locale):
        raise ServiceError("bad_locale", "Ngôn ngữ phải có dạng vi-VN hoặc en-US.")
    timezone = (data.get("timezone") or "").strip()
    if timezone not in zoneinfo.available_timezones():
        raise ServiceError("bad_timezone", "Múi giờ không hợp lệ (ví dụ Asia/Ho_Chi_Minh).")
    geo = data.get("geolocation")
    if geo is not None:
        try:
            lat, lon = float(geo["latitude"]), float(geo["longitude"])
            acc = float(geo.get("accuracy", 50))
        except (KeyError, TypeError, ValueError):
            raise ServiceError("bad_geolocation", "Vị trí cần có vĩ độ và kinh độ.") from None
        if not (-90 <= lat <= 90 and -180 <= lon <= 180 and 1 <= acc <= 10000):
            raise ServiceError("bad_geolocation", "Vị trí nằm ngoài phạm vi hợp lệ.")
        geo = {"latitude": lat, "longitude": lon, "accuracy": acc}
    request = {"target_os": target_os, "locale": locale, "timezone": timezone, "geolocation": geo}
    if data.get("brand"):
        if data["brand"] not in ("Chrome", "Edge"):
            raise ServiceError("bad_brand", "Brand chỉ là Chrome hoặc Edge.")
        request["brand"] = data["brand"]
    return request


MAX_START_URLS = 10


def check_start_urls(value: Any) -> list[str]:
    """Trang mở sẵn: http(s) only, no user:password in the URL (it would be
    stored and shown in clear), at most 10, duplicates dropped."""
    from urllib.parse import urlsplit

    urls: list[str] = []
    for raw in value or []:
        url = (raw or "").strip()
        if not url:
            continue
        if "://" not in url:
            url = "https://" + url
        try:
            parts = urlsplit(url)
            parts.port  # noqa: B018 - raises on a non-numeric port ("javascript:alert(1)" read as host:port)
        except ValueError:
            parts = None
        if parts is None or parts.scheme not in ("http", "https") or not parts.hostname or len(url) > 2000:
            raise ServiceError("bad_start_url", f"Trang mở sẵn không hợp lệ: {url[:80]}")
        if parts.username or parts.password:
            raise ServiceError("bad_start_url", "Trang mở sẵn không được chứa tên đăng nhập hoặc mật khẩu.")
        if url not in urls:
            urls.append(url)
    if len(urls) > MAX_START_URLS:
        raise ServiceError("bad_start_url", f"Tối đa {MAX_START_URLS} trang mở sẵn.")
    return urls


DESKTOP_ENGINES = ("fingerprint_chromium", "shardx_chromium", "aliasmode_chromium", "aliasmode_firefox", "chromaphore_chromium")
RUNTIME_MODES = ("server", "desktop")


def _home_machine(conn: psycopg.Connection, ctx: Ctx, worker_id: Any) -> dict[str, Any]:
    """A desktop profile's home (ADR-006): the machine named, or the creator's
    own one when they have exactly one. Only an admin puts a profile on
    someone else's machine."""
    if worker_id:
        # Scoped to this workspace: an admin naming another company's worker id must not be
        # able to put a profile on it (review 20/11, item 7).
        row = conn.execute("""SELECT w.id, w.host_os, w.owner_operator_id, w.cpu_count, o.role AS owner_role
                              FROM worker w
                              JOIN operator o ON o.id = w.owner_operator_id
                              WHERE w.id = %s AND w.owner_operator_id IS NOT NULL AND o.workspace_id = %s""",
                           (str(worker_id), ctx.workspace_id)).fetchone()
        if row is None:
            raise ServiceError("bad_home_machine", "Không tìm thấy máy này.")
        if row["owner_operator_id"] != ctx.operator_id and not ctx.is_admin:
            raise rbac.Forbidden("not_your_machine", "Chỉ tạo profile trên máy của chính bạn.")
        return row
    rows = conn.execute("""SELECT id, host_os, owner_operator_id, cpu_count FROM worker
                           WHERE owner_operator_id = %s ORDER BY last_seen_at DESC""", (ctx.operator_id,)).fetchall()
    if not rows:
        raise ServiceError("no_desktop_machine", "Bạn chưa ghép máy nào. Mở app ProfileHub trên máy của bạn để ghép máy.")
    if len(rows) > 1:
        raise ServiceError("choose_machine", "Bạn có nhiều máy: chọn máy sẽ giữ profile này.")
    return rows[0]


def _with_preset(data: dict[str, Any]) -> dict[str, Any]:
    """Fill the fields a marketplace preset provides, never overwrite the operator's.

    The preset is a starting point: if the form already says en-GB and Asia/London,
    those win, and `align_geo` can still correct them from the proxy's real exit.
    """
    preset_id = data.get("preset") or data.get("preset_id")
    if not preset_id:
        return data
    try:
        filled = presets.apply(str(preset_id))
    except presets.PresetError as exc:
        raise ServiceError(exc.code, exc.message) from None
    out = dict(data)
    for key, value in filled.items():
        if key in ("start_urls", "tags"):
            if not out.get(key):
                out[key] = value
            continue
        if not out.get(key):
            out[key] = value
    return out


def _device(conn: psycopg.Connection, engine: str, target_os: str, device: Any,
            max_cores: int | None = None, kind: str | None = None) -> dict[str, Any]:
    """The device preset (engines/devices.py): the one chosen in the form, or a
    random one. Its core count must fit a worker that runs this engine (a
    desktop profile: its home machine)."""
    max_cores = max_cores or max_cpu_count(conn, engine)
    try:
        if device is None:
            return devices.draw(engine, target_os, kind=kind, max_cores=max_cores)
        return devices.normalize(engine, target_os, device, max_cores=max_cores)
    except devices.DeviceError as e:
        raise ServiceError(f"bad_device_{e.field}", f"Cấu hình máy: {e}.") from None


def _engine_build(conn: psycopg.Connection, engine: str, allow_experimental: bool) -> dict[str, Any]:
    if engine not in ENGINE_LABELS:
        raise ServiceError("bad_engine", "Engine không hợp lệ.")
    build = conn.execute(
        """SELECT * FROM engine_build WHERE engine = %s ORDER BY enabled_for_new DESC, created_at DESC LIMIT 1""",
        (engine,),
    ).fetchone()
    if build is None or not build["enabled_for_new"]:
        note = f" {build['notes']}" if build is not None and build["notes"] else ""
        raise ServiceError("engine_unavailable", f"{ENGINE_LABELS[engine]} chưa bật cho profile mới.{note}")
    if build["readiness"] != "qualified" and not allow_experimental:
        raise ServiceError(
            "engine_not_qualified",
            f"{ENGINE_LABELS[engine]} {build['browser_version']} chưa đạt qualify; chỉ dùng ở môi trường thử nghiệm.",
        )
    return build


def _free_persona(conn: psycopg.Connection, workspace_id: UUID, target_os: str, seed: int,
                  wanted_variant: str = "") -> tuple[str | None, str | None]:
    """The captured device this profile will claim, unique inside the workspace.

    The library has 120 clean Windows machines; two profiles presenting the same GPU,
    screen and font set are a link a site can draw between accounts, so the persona is
    pinned here (not drawn on the worker) and an already used one is skipped."""
    from ..engines import shardx_chromium

    pool = shardx_chromium.personas_for(target_os)
    if not pool:
        return None, None
    rows = conn.execute(
        # The claim counts from the moment a profile is created: one that still waits
        # for its identity has no summary yet, only the persona pinned on its request.
        """SELECT coalesce(fingerprint_summary->>'persona', identity_request->>'persona') AS persona,
                  coalesce(fingerprint_summary->>'variant', identity_request->>'persona_variant') AS variant
           FROM browser_profile
           WHERE workspace_id = %s AND deleted_at IS NULL""",
        (workspace_id,)).fetchall()
    used = {row["persona"] for row in rows if row["persona"]}
    # A machine is a (persona, screen, cores) triple: 120 clean Windows captures times the
    # screen/CPU combinations already drawn per profile (decision 20/11/2026, item 5).
    used_variants = {(row["persona"], row["variant"]) for row in rows if row["persona"]}
    digest = hashlib.blake2b(str(seed).encode(), digest_size=8).digest()
    start = int.from_bytes(digest, "big") % len(pool)
    for offset in range(len(pool)):
        candidate = pool[(start + offset) % len(pool)]
        if candidate not in used:
            return candidate, wanted_variant or None
    if wanted_variant:
        for offset in range(len(pool)):
            candidate = pool[(start + offset) % len(pool)]
            if (candidate, wanted_variant) not in used_variants:
                return candidate, wanted_variant
    return pool[start], wanted_variant or None  # more profiles than machines: reuse, seeds still differ


def _check_proxy_free(conn: psycopg.Connection, ctx: Ctx, proxy_id: UUID, exclude_profile: UUID | None = None) -> None:
    proxy = conn.execute("SELECT id FROM proxy WHERE id = %s AND workspace_id = %s AND deleted_at IS NULL",
                         (proxy_id, ctx.workspace_id)).fetchone()
    if proxy is None:
        raise NotFound("proxy_not_found", "Không tìm thấy proxy.")
    used = conn.execute(
        "SELECT id, name FROM browser_profile WHERE proxy_id = %s AND deleted_at IS NULL AND id IS DISTINCT FROM %s",
        (proxy_id, exclude_profile),
    ).fetchone()
    if used:
        raise Conflict("proxy_in_use", f"Proxy đã gắn với profile {used['name']}. Mỗi proxy chỉ cho một profile.",
                       action="choose_other_proxy")


def create(conn: psycopg.Connection, ctx: Ctx, data: dict[str, Any], allow_experimental: bool) -> dict[str, Any]:
    data = _with_preset(data)
    if not ctx.is_admin:
        data = {**data, "assignee_id": ctx.operator_id, "allow_host_drift": False}
    name = (data.get("name") or "").strip()
    if not 1 <= len(name) <= 120:
        raise ServiceError("bad_name", "Tên profile cần 1–120 ký tự.")
    from ..engines import DEFAULT_ENGINE
    engine = DEFAULT_ENGINE if data.get("engine") is None else data.get("engine")
    build = _engine_build(conn, engine, allow_experimental)
    mode = data.get("runtime_mode") or "server"
    if mode not in RUNTIME_MODES:
        raise ServiceError("bad_runtime_mode", "Chế độ chạy không hợp lệ.")
    home = None
    if mode == "desktop":
        if engine not in DESKTOP_ENGINES:
            raise ServiceError("desktop_engine",
                               "Profile chạy trên máy chỉ dùng engine có bản desktop (fingerprint-chromium, ShardX, Aliasmode).")
        home = _home_machine(conn, ctx, data.get("home_worker_id"))
        drift = engine == "shardx_chromium" and bool(data.get("allow_host_drift"))
        if drift:
            # The explicit, audited escape hatch (migration 0020): the persona may
            # differ from the machine. Windows is the default persona then, the
            # CreepJS-clean family (docs/plan/SHARDX_PERSONA_AUDIT.md).
            if not data.get("target_os"):
                data = {**data, "target_os": "windows"}
        elif not data.get("target_os"):
            # Host lock (0020): the ShardX build differs per platform, so without the
            # escape hatch a profile is created for the OS of the machine that will run
            # it. Otherwise it could be created and then never opened.
            data = {**data, "target_os": home["host_os"]}
        elif data.get("preset") and data["target_os"] != home["host_os"]:
            # A marketplace preset names Windows (the shoppers' OS), but a profile on a
            # person's Mac must be macOS: fonts, screen and scrollbars are the machine's.
            # The preset keeps its locale, timezone, tags and start URLs.
            data = {**data, "target_os": home["host_os"], "platform_version": None}
        if data["target_os"] != home["host_os"] and not drift and not engine.startswith("aliasmode_"):
            if engine == "shardx_chromium":
                raise ServiceError(
                    "desktop_os_mismatch",
                    "Profile ShardX chỉ mở trên agent cùng hệ điều hành với persona. Chọn một máy "
                    f"{data['target_os']}, hoặc để admin bật “cho phép lệch hệ điều hành” cho profile này.")
            raise ServiceError("desktop_os_mismatch", "Profile trên máy phải cùng hệ điều hành với máy: font, màn hình "
                                                      "và thanh cuộn là của máy thật.")
    request = _check_identity_request(data)
    if engine != "fingerprint_chromium":
        request.pop("brand", None)
    request["device"] = _device(conn, engine, request["target_os"], data.get("device"),
                                home["cpu_count"] if home else None, data.get("device_kind"))
    # The preset may ask for a concrete OS version (client hints): keep it when the
    # catalog allows it, otherwise the drawn one stands.
    wanted_version = data.get("platform_version")
    if wanted_version and request["device"] and devices.valid_os_version(request["target_os"], wanted_version):
        request["device"]["os_version"] = wanted_version
    # One persona seed per profile, unique in the workspace: canvas / WebGL / audio
    # / font noise can never be shared with another profile (services/fingerprints.py).
    seed = fingerprints.draw_seed(conn, ctx.workspace_id)
    request["seed"] = seed
    if engine == "shardx_chromium":
        device = request.get("device") or {}
        screen = device.get("screen") or {}
        variant = f"{screen.get('width')}x{screen.get('height')}@{device.get('cores')}"
        picked = _free_persona(conn, ctx.workspace_id, request["target_os"], seed,
                              wanted_variant=variant)
        request["persona"], request["persona_variant"] = picked
    if conn.execute("SELECT 1 FROM browser_profile WHERE workspace_id = %s AND lower(name) = lower(%s) AND deleted_at IS NULL",
                    (ctx.workspace_id, name)).fetchone():
        raise Conflict("name_taken", "Tên profile đã tồn tại.")
    proxy_id = data.get("proxy_id")
    if proxy_id:
        _check_proxy_free(conn, ctx, proxy_id)
    # A profile without a proxy goes straight to the network. That used to be
    # refused everywhere; the owner asked for it, so it is now an explicit,
    # per-profile decision that is stored and audited (migration 0017).
    direct = bool(data.get("allow_direct_egress")) and proxy_id is None
    # Roaming: the profile follows the person, not one machine (migration 0018). Only a
    # desktop profile can roam; a server profile already runs wherever there is a slot.
    roaming = bool(data.get("roaming")) and mode == "desktop"
    # Only ShardX has a host lock to lift (migration 0020).
    host_drift = bool(data.get("allow_host_drift")) and engine == "shardx_chromium"
    tags = sorted({t.strip()[:40] for t in data.get("tags") or [] if t and t.strip()})[:20]
    start_urls = check_start_urls(data.get("start_urls"))
    if data.get("group_id") is not None and not conn.execute(
        "SELECT 1 FROM profile_group WHERE id = %s AND workspace_id = %s",
        (data["group_id"], ctx.workspace_id),
    ).fetchone():
        raise NotFound("group_not_found", "Không tìm thấy thư mục.")
    if data.get("assignee_id") is not None and not conn.execute(
        "SELECT 1 FROM operator WHERE id = %s AND workspace_id = %s",
        (data["assignee_id"], ctx.workspace_id),
    ).fetchone():
        raise NotFound("operator_not_found", "Không tìm thấy nhân sự.")
    row = conn.execute(
        """INSERT INTO browser_profile (workspace_id, name, group_id, tags, note, assignee_id, engine,
                                        engine_build_id, target_os, identity_request, proxy_id, start_urls,
                                        runtime_mode, home_worker_id, fingerprint_seed, allow_direct_egress, roaming,
                                        allow_host_drift, lifecycle_state, pending_operation, state_reason, created_by)
           VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, 'maintenance', 'initial',
                   'waiting_for_worker', %s)
           RETURNING id""",
        (ctx.workspace_id, name, data.get("group_id"), tags, (data.get("note") or "")[:4000],
         data.get("assignee_id"), engine, build["id"], request["target_os"], Jsonb(request), proxy_id,
         start_urls, mode, home["id"] if home else None, seed, direct, roaming,
         host_drift, ctx.operator_id),
    ).fetchone()
    audit(conn, ctx, "profile.create", target_kind="profile", target_id=row["id"], profile_id=row["id"],
          details={"engine": engine, "build": build["id"], "target_os": request["target_os"],
                   "device": request["device"], "proxy_id": str(proxy_id) if proxy_id else None,
                   "allow_direct_egress": direct, "roaming": roaming, "allow_host_drift": host_drift,
                   "runtime_mode": mode, **({"home_machine": home["id"]} if home else {})})
    return get(conn, ctx, row["id"])


_LANG_FOR_COUNTRY = {
    "VN": "vi", "US": "en", "GB": "en", "AU": "en", "CA": "en", "NZ": "en", "IE": "en", "SG": "en",
    "PH": "en", "IN": "en", "MY": "ms", "ID": "id", "TH": "th", "JP": "ja", "KR": "ko", "CN": "zh",
    "TW": "zh", "HK": "zh", "BR": "pt", "PT": "pt", "ES": "es", "MX": "es", "AR": "es", "CL": "es",
    "CO": "es", "FR": "fr", "BE": "fr", "DE": "de", "AT": "de", "CH": "de", "IT": "it", "NL": "nl",
    "PL": "pl", "RU": "ru", "UA": "uk", "TR": "tr", "SA": "ar", "AE": "ar", "EG": "ar", "IL": "he",
    "SE": "sv", "NO": "no", "DK": "da", "FI": "fi", "CZ": "cs", "RO": "ro", "HU": "hu", "GR": "el",
}

_DEFAULT_TZ_FOR_COUNTRY = {
    "VN": "Asia/Ho_Chi_Minh", "US": "America/New_York", "GB": "Europe/London", "AU": "Australia/Sydney",
    "CA": "America/Toronto", "NZ": "Pacific/Auckland", "IE": "Europe/Dublin", "SG": "Asia/Singapore",
    "PH": "Asia/Manila", "IN": "Asia/Kolkata", "MY": "Asia/Kuala_Lumpur", "ID": "Asia/Jakarta",
    "TH": "Asia/Bangkok", "JP": "Asia/Tokyo", "KR": "Asia/Seoul", "CN": "Asia/Shanghai",
    "TW": "Asia/Taipei", "HK": "Asia/Hong_Kong", "BR": "America/Sao_Paulo", "PT": "Europe/Lisbon",
    "ES": "Europe/Madrid", "MX": "America/Mexico_City", "AR": "America/Argentina/Buenos_Aires",
    "CL": "America/Santiago", "CO": "America/Bogota", "FR": "Europe/Paris", "BE": "Europe/Brussels",
    "DE": "Europe/Berlin", "AT": "Europe/Vienna", "CH": "Europe/Zurich", "IT": "Europe/Rome",
    "NL": "Europe/Amsterdam", "PL": "Europe/Warsaw", "RU": "Europe/Moscow", "UA": "Europe/Kyiv",
    "TR": "Europe/Istanbul", "SA": "Asia/Riyadh", "AE": "Asia/Dubai", "EG": "Africa/Cairo",
    "IL": "Asia/Jerusalem", "SE": "Europe/Stockholm", "NO": "Europe/Oslo", "DK": "Europe/Copenhagen",
    "FI": "Europe/Helsinki", "CZ": "Europe/Prague", "RO": "Europe/Bucharest", "HU": "Europe/Budapest",
    "GR": "Europe/Athens",
}


def _apply_location(
    conn: psycopg.Connection,
    profile: dict[str, Any],
    *,
    timezone: str,
    locale: str,
    clear_geolocation: bool = False,
) -> None:
    profile_id = profile["id"]
    request = dict(profile["identity_request"] or {})
    request["timezone"] = timezone
    request["locale"] = locale
    if clear_geolocation:
        request["geolocation"] = None
    conn.execute("UPDATE browser_profile SET identity_request = %s, updated_at = now() WHERE id = %s",
                 (Jsonb(request), profile_id))

    if profile["current_identity_version"] is not None:
        row = conn.execute(
            "SELECT * FROM identity_version WHERE profile_id = %s AND is_current",
            (profile_id,),
        ).fetchone()
        if row is not None:
            raw = json.loads(row["canonical"]) if row["canonical"] else {
                "engine": row["engine"],
                "engine_build_id": row["engine_build_id"],
                "config_schema_version": row["config_schema_version"],
                "target_os": row["target_os"],
                "locale": row["locale"],
                "timezone": row["timezone"],
                "geolocation": row["geolocation"],
                "payload": row["payload"],
            }
            patched = patch_identity_location(profile["engine"], raw, timezone=timezone, locale=locale)
            ident = Identity.from_canonical(patched)
            engines.get_provider(profile["engine"]).validate_identity(ident)
            eb = conn.execute("SELECT browser_version FROM engine_build WHERE id = %s",
                              (profile["engine_build_id"],)).fetchone()
            fingerprints.publish(conn, profile_id, ident.canonical(), eb["browser_version"] if eb else "")


def _ensure_closed_for_location(conn: psycopg.Connection, profile: dict[str, Any], message: str) -> None:
    if profile["lifecycle_state"] not in ("ready", "maintenance", "binding_conflict"):
        raise Conflict("profile_busy", message, action="close_first")
    if conn.execute("SELECT 1 FROM runtime WHERE profile_id = %s AND stop_confirmed_at IS NULL",
                    (profile["id"],)).fetchone():
        raise Conflict("profile_busy", message, action="close_first")


def align_geo(conn: psycopg.Connection, ctx: Ctx, profile_id: UUID) -> dict[str, Any]:
    """Make the profile claim the place its proxy actually exits from (closed profile)."""
    rbac.require_admin_or_self_owned(conn, ctx, profile_id)
    profile = conn.execute(
        """SELECT * FROM browser_profile WHERE id = %s AND workspace_id = %s AND deleted_at IS NULL FOR UPDATE""",
        (profile_id, ctx.workspace_id)).fetchone()
    if profile is None:
        raise NotFound("profile_not_found", "Không tìm thấy profile.")
    _ensure_closed_for_location(conn, profile, "Đóng profile trước khi khớp GEO theo proxy.")
    if not profile["proxy_id"]:
        raise ServiceError("proxy_missing", "Profile chưa gắn proxy. Gắn proxy rồi kiểm trước.")
    check = conn.execute(
        """SELECT country, timezone, exit_ip FROM proxy_check WHERE proxy_id = %s AND ok
           ORDER BY checked_at DESC LIMIT 1""", (profile["proxy_id"],)).fetchone()
    if check is None or not check["country"]:
        raise ServiceError("proxy_check_missing", "Chưa có lần kiểm proxy thành công nào. Bấm Kiểm tra trước.")
    country = check["country"].upper()
    language = _LANG_FOR_COUNTRY.get(country)
    if not language:
        raise ServiceError("country_unsupported", f"Chưa có bản đồ ngôn ngữ cho quốc gia {country}.")
    request = dict(profile["identity_request"] or {})
    before = {"timezone": request.get("timezone"), "locale": request.get("locale")}
    new_tz = check["timezone"] or request.get("timezone")
    new_locale = f"{language}-{country}"
    if before.get("timezone") == new_tz and before.get("locale") == new_locale:
        return get(conn, ctx, profile_id)
    _apply_location(
        conn,
        profile,
        timezone=new_tz,
        locale=new_locale,
        clear_geolocation=(new_locale != before.get("locale")),
    )
    audit(conn, ctx, "profile.align_geo", target_kind="profile", target_id=profile_id, profile_id=profile_id,
          details={"before": before, "after": {"timezone": new_tz, "locale": new_locale},
                   "country": country, "exit_ip": str(check.get("exit_ip") or "") or None})
    return get(conn, ctx, profile_id)


def sync_location_from_proxy(conn: psycopg.Connection, ctx: Ctx, profile_id: UUID, proxy_id: UUID) -> dict[str, str] | None:
    """Automatically align a closed profile's timezone and locale when attaching/replacing a proxy.

    Prefers the latest successful `proxy_check` timezone/country, falling back to `proxy.expected_country`.
    No-op if the proxy has neither or if the profile is not closed.
    """
    profile = conn.execute(
        "SELECT * FROM browser_profile WHERE id = %s AND deleted_at IS NULL FOR UPDATE",
        (profile_id,),
    ).fetchone()
    if profile is None or profile["lifecycle_state"] not in ("ready", "maintenance", "binding_conflict"):
        return None
    if conn.execute("SELECT 1 FROM runtime WHERE profile_id = %s AND stop_confirmed_at IS NULL",
                    (profile_id,)).fetchone():
        return None

    check = conn.execute(
        """SELECT country, timezone, exit_ip FROM proxy_check WHERE proxy_id = %s AND ok
           ORDER BY checked_at DESC LIMIT 1""",
        (proxy_id,),
    ).fetchone()
    px = conn.execute("SELECT expected_country FROM proxy WHERE id = %s AND deleted_at IS NULL", (proxy_id,)).fetchone()

    country = ((check["country"] if check else None) or (px["expected_country"] if px else None) or "").strip().upper() or None
    avail_tz = zoneinfo.available_timezones()
    measured_tz = (check["timezone"] or "").strip() if check and check.get("timezone") else ""
    default_tz = _DEFAULT_TZ_FOR_COUNTRY.get(country) if country else None
    candidate_tz = measured_tz if measured_tz in avail_tz else (default_tz if default_tz and default_tz in avail_tz else None)
    candidate_locale = f"{_LANG_FOR_COUNTRY[country]}-{country}" if country and country in _LANG_FOR_COUNTRY else None

    if candidate_tz is None and candidate_locale is None:
        return None

    request = dict(profile["identity_request"] or {})
    before = {"timezone": request.get("timezone"), "locale": request.get("locale")}
    new_tz = candidate_tz or before.get("timezone") or ""
    new_locale = candidate_locale or before.get("locale") or ""
    if new_tz not in avail_tz or not new_locale or not _LOCALE.match(new_locale):
        return None
    if before.get("timezone") == new_tz and before.get("locale") == new_locale:
        return None

    _apply_location(
        conn,
        profile,
        timezone=new_tz,
        locale=new_locale,
        clear_geolocation=(new_locale != before.get("locale")),
    )
    audit(
        conn,
        ctx,
        "profile.auto_align_geo",
        target_kind="profile",
        target_id=profile_id,
        profile_id=profile_id,
        details={
            "before": before,
            "after": {"timezone": new_tz, "locale": new_locale},
            "proxy_id": str(proxy_id),
            "country": country,
            "source": "proxy_check" if measured_tz in avail_tz else "expected_country",
        },
    )
    return {"timezone": new_tz, "locale": new_locale}


def update_location(conn: psycopg.Connection, ctx: Ctx, profile_id: UUID, data: dict[str, Any]) -> dict[str, Any]:
    """Admin or self-owner: update timezone and/or locale of a closed profile, keeping cookies/snapshots intact."""
    rbac.require_admin_or_self_owned(conn, ctx, profile_id)
    profile = conn.execute(
        """SELECT * FROM browser_profile WHERE id = %s AND workspace_id = %s AND deleted_at IS NULL FOR UPDATE""",
        (profile_id, ctx.workspace_id)).fetchone()
    if profile is None:
        raise NotFound("profile_not_found", "Không tìm thấy profile.")
    _ensure_closed_for_location(conn, profile, "Đóng profile trước khi đổi múi giờ hoặc ngôn ngữ.")
    request = dict(profile["identity_request"] or {})
    before = {"timezone": request.get("timezone"), "locale": request.get("locale")}
    tz = (data.get("timezone") if data.get("timezone") is not None else before["timezone"] or "").strip()
    if tz not in zoneinfo.available_timezones():
        raise ServiceError("bad_timezone", "Múi giờ không hợp lệ (ví dụ Asia/Ho_Chi_Minh).")
    loc = (data.get("locale") if data.get("locale") is not None else before["locale"] or "").strip()
    if not _LOCALE.match(loc):
        raise ServiceError("bad_locale", "Ngôn ngữ phải có dạng vi-VN hoặc en-US.")
    if before.get("timezone") == tz and before.get("locale") == loc:
        return get(conn, ctx, profile_id)
    _apply_location(conn, profile, timezone=tz, locale=loc)
    audit(conn, ctx, "profile.update_location", target_kind="profile", target_id=profile_id, profile_id=profile_id,
          details={"before": before, "after": {"timezone": tz, "locale": loc}})
    return get(conn, ctx, profile_id)


MAX_BATCH = 100
_BATCH_ITEM_KEYS = ("name", "proxy_id", "locale", "timezone", "geolocation", "device")
# `shared` may carry runtime_mode / home_worker_id: a batch lands on one machine.


def create_batch(conn: psycopg.Connection, ctx: Ctx, shared: dict[str, Any], items: list[dict[str, Any]],
                 allow_experimental: bool) -> dict[str, Any]:
    """Many profiles in one go, all or none (one transaction). `shared` is
    what every profile gets (engine, OS, folder, tags, assignee, location,
    proxy exit policy); each item has its name and may bring its own proxy
    line (created first, like the single form), proxy country, location and
    device (a random one when absent, engines/devices.py). Every profile goes
    through `create`, so it is checked and audited exactly like a single one."""
    if not 1 <= len(items) <= MAX_BATCH:
        raise ServiceError("batch_size", f"Mỗi lần tạo từ 1 đến {MAX_BATCH} profile.")
    seen: set[str] = set()
    for item in items:
        key = (item.get("name") or "").strip().lower()
        if key in seen:
            raise ServiceError("batch_duplicate_name", f"Tên “{item['name'].strip()}” lặp lại trong danh sách.")
        seen.add(key)
    created = []
    for n, item in enumerate(items, 1):
        data = {**shared, **{k: item[k] for k in _BATCH_ITEM_KEYS if item.get(k) is not None}}
        try:
            if item.get("proxy_text"):
                proxy = proxies.create(conn, ctx, {
                    "text": item["proxy_text"], "exit_policy": shared.get("exit_policy"),
                    "expected_country": item.get("proxy_country") or shared.get("proxy_country")})
                data["proxy_id"] = proxy["id"]
            created.append(create(conn, ctx, data, allow_experimental))
        except ServiceError as e:
            # The whole batch rolls back; say which profile stopped it.
            raise type(e)(e.code, f"Profile {n} ({(item.get('name') or '').strip()}): {e.message}", e.action,
                          None, index=n) from None
    audit(conn, ctx, "profile.batch_create", target_kind="workspace", target_id=ctx.workspace_id,
          details={"count": len(created), "engine": shared.get("engine"), "target_os": shared.get("target_os")})
    return {"count": len(created), "created": [{"id": str(p["id"]), "name": p["name"]} for p in created]}


EDITABLE = ("name", "group_id", "tags", "note", "assignee_id", "proxy_id", "start_urls",
            "allow_direct_egress", "roaming", "allow_host_drift")
# flag -> its own audit action (the generic profile.update only lists field names)
LAUNCH_FLAGS = {"allow_direct_egress": "profile.direct_egress", "roaming": "profile.roaming",
                "allow_host_drift": "profile.host_drift"}


def update(conn: psycopg.Connection, ctx: Ctx, profile_id: UUID, data: dict[str, Any]) -> dict[str, Any]:
    if "engine" in data:
        raise ServiceError("engine_fixed", "Không đổi engine của profile đã tạo. Tạo profile mới nếu cần engine khác.")
    eff = rbac.effective(conn, ctx, profile_id)
    row = conn.execute("SELECT * FROM browser_profile WHERE id = %s AND deleted_at IS NULL FOR UPDATE",
                       (profile_id,)).fetchone()
    if row is None:
        raise NotFound("profile_not_found", "Không tìm thấy profile.")
    changes = {k: data[k] for k in EDITABLE if k in data}
    wants_direct = bool(changes.get("allow_direct_egress", row["allow_direct_egress"]))
    has_proxy = changes.get("proxy_id", row["proxy_id"]) if "proxy_id" in changes else row["proxy_id"]
    if wants_direct and has_proxy:
        raise ServiceError("direct_egress_with_proxy",
                           "Profile đã có proxy thì không bật ra mạng trực tiếp. Gỡ proxy trước nếu muốn.")
    if not changes:
        return get(conn, ctx, profile_id)
    # Where and how a profile may launch (no proxy, on any of the person's machines,
    # on another OS than its persona) is the workspace's policy, not a config detail:
    # admin only, like the proxy itself.
    self_owned = (not ctx.is_admin) and row["created_by"] == ctx.operator_id and row["assignee_id"] == ctx.operator_id
    admin_only = {"assignee_id", "allow_host_drift"} if self_owned else {"assignee_id", "proxy_id", "group_id", *LAUNCH_FLAGS}
    if admin_only & changes.keys() and not ctx.is_admin:
        raise rbac.Forbidden("admin_only", "Chỉ quản trị viên đổi nhóm, người phụ trách, proxy hoặc các cờ "
                                           "ra mạng trực tiếp / roaming / lệch hệ điều hành.")
    for flag, action in LAUNCH_FLAGS.items():
        if flag not in changes:
            continue
        if not isinstance(changes[flag], bool):
            raise ServiceError("bad_value", f"{flag} phải là true hoặc false.")
        if flag == "roaming" and changes[flag] and row["runtime_mode"] != "desktop":
            raise ServiceError("roaming_desktop_only", "Chỉ profile chạy trên máy nhân viên mới bật roaming.")
        if flag == "allow_host_drift" and changes[flag] and row["engine"] != "shardx_chromium":
            raise ServiceError("host_drift_shardx_only", "Chỉ profile ShardX có khóa hệ điều hành để nới.")
        if changes[flag] != bool(row[flag]):
            # The value, not just the field name: the trail must show who lifted what.
            audit(conn, ctx, action, target_kind="profile", target_id=profile_id, profile_id=profile_id,
                  details={"allow": changes[flag], "was": bool(row[flag])})
    if not eff.can_edit_config:
        raise rbac.Forbidden("permission_denied", "Bạn không có quyền sửa profile này.", action="contact_admin")
    if "group_id" in changes and changes["group_id"] is not None and not conn.execute(
        "SELECT 1 FROM profile_group WHERE id = %s AND workspace_id = %s",
        (changes["group_id"], ctx.workspace_id),
    ).fetchone():
        raise NotFound("group_not_found", "Không tìm thấy thư mục.")
    if "assignee_id" in changes and changes["assignee_id"] is not None and not conn.execute(
        "SELECT 1 FROM operator WHERE id = %s AND workspace_id = %s",
        (changes["assignee_id"], ctx.workspace_id),
    ).fetchone():
        raise NotFound("operator_not_found", "Không tìm thấy nhân sự.")
    if "proxy_id" in changes:
        if row["lifecycle_state"] not in ("ready", "maintenance", "binding_conflict"):
            raise Conflict("profile_busy", "Chỉ đổi proxy khi profile đang đóng.", action="close_first")
        if changes["proxy_id"]:
            _check_proxy_free(conn, ctx, changes["proxy_id"], exclude_profile=profile_id)
    if "name" in changes:
        changes["name"] = (changes["name"] or "").strip()
        if not 1 <= len(changes["name"]) <= 120:
            raise ServiceError("bad_name", "Tên profile cần 1–120 ký tự.")
        if conn.execute("""SELECT 1 FROM browser_profile WHERE workspace_id = %s AND lower(name) = lower(%s)
                           AND deleted_at IS NULL AND id <> %s""", (ctx.workspace_id, changes["name"], profile_id)).fetchone():
            raise Conflict("name_taken", "Tên profile đã tồn tại.")
    if "tags" in changes:
        changes["tags"] = sorted({t.strip()[:40] for t in changes["tags"] or [] if t and t.strip()})[:20]
    if "note" in changes:
        changes["note"] = (changes["note"] or "")[:4000]
    if "start_urls" in changes:
        changes["start_urls"] = check_start_urls(changes["start_urls"])
    sets = ", ".join(f"{k} = %({k})s" for k in changes)
    conn.execute(f"UPDATE browser_profile SET {sets}, updated_at = now() WHERE id = %(id)s", {**changes, "id": profile_id})
    if "proxy_id" in changes and changes["proxy_id"] is not None and changes["proxy_id"] != row["proxy_id"]:
        sync_location_from_proxy(conn, ctx, profile_id, changes["proxy_id"])
    if row["lifecycle_state"] == "binding_conflict" and (changes.get("proxy_id") or changes.get("allow_direct_egress")):
        from ..coordinator import core as coordinator_core

        coordinator_core.recompute_state(conn, profile_id)
    audit(conn, ctx, "profile.update", target_kind="profile", target_id=profile_id, profile_id=profile_id,
          details={"fields": sorted(changes), **({"proxy_id": str(changes["proxy_id"]) if changes.get("proxy_id") else None}
                                               if "proxy_id" in changes else {})})
    return get(conn, ctx, profile_id)


def delete(conn: psycopg.Connection, ctx: Ctx, profile_id: UUID) -> None:
    rbac.require_admin_or_self_owned(conn, ctx, profile_id)
    row = conn.execute("SELECT * FROM browser_profile WHERE id = %s AND workspace_id = %s AND deleted_at IS NULL FOR UPDATE",
                       (profile_id, ctx.workspace_id)).fetchone()
    if row is None:
        raise NotFound("profile_not_found", "Không tìm thấy profile.")
    # Only a profile with no runtime and no data operation in flight may go to the trash.
    deletable = row["lifecycle_state"] == "ready" or (
        row["lifecycle_state"] == "maintenance" and row["pending_operation"] == "initial" and row["head_session_rev"] is None
    )
    if not deletable:
        raise Conflict("profile_busy", "Chỉ xóa profile đang Sẵn sàng (không chạy, không chờ khôi phục).",
                       action="close_first")
    conn.execute("UPDATE browser_profile SET deleted_at = now(), deleted_by = %s, updated_at = now() WHERE id = %s",
                 (ctx.operator_id, profile_id))
    from ..coordinator.placement import cancel_for_profile

    cancelled = cancel_for_profile(conn, profile_id, "profile_deleted")
    audit(conn, ctx, "profile.delete", target_kind="profile", target_id=profile_id, profile_id=profile_id,
          details={"cancelled_open_requests": cancelled} if cancelled else None)


def restore(conn: psycopg.Connection, ctx: Ctx, profile_id: UUID) -> dict[str, Any]:
    """Bring a profile back from the trash. A proxy now used elsewhere makes it
    binding_conflict (not runnable) instead of silently sharing the proxy."""
    rbac.require_admin_or_self_owned(conn, ctx, profile_id)
    row = conn.execute("SELECT * FROM browser_profile WHERE id = %s AND workspace_id = %s AND deleted_at IS NOT NULL FOR UPDATE",
                       (profile_id, ctx.workspace_id)).fetchone()
    if row is None:
        raise NotFound("profile_not_found", "Không tìm thấy profile trong thùng rác.")
    name_taken = conn.execute("""SELECT 1 FROM browser_profile WHERE workspace_id = %s AND lower(name) = lower(%s)
                                 AND deleted_at IS NULL""", (ctx.workspace_id, row["name"])).fetchone()
    if name_taken:
        raise Conflict("name_taken", "Đã có profile khác cùng tên. Đổi tên profile kia trước.")
    proxy_taken = row["proxy_id"] and conn.execute(
        "SELECT 1 FROM browser_profile WHERE proxy_id = %s AND deleted_at IS NULL", (row["proxy_id"],)).fetchone()
    proxy_missing = row["proxy_id"] and not conn.execute(
        "SELECT 1 FROM proxy WHERE id = %s AND deleted_at IS NULL", (row["proxy_id"],)).fetchone()
    if proxy_taken or proxy_missing:
        reason = "proxy_deleted" if proxy_missing and not proxy_taken else "proxy_reassigned"
        conn.execute("""UPDATE browser_profile SET deleted_at = NULL, deleted_by = NULL, proxy_id = NULL,
                        lifecycle_state = 'binding_conflict', state_reason = %s, updated_at = now()
                        WHERE id = %s""", (reason, profile_id))
    else:
        conn.execute("UPDATE browser_profile SET deleted_at = NULL, deleted_by = NULL, updated_at = now() WHERE id = %s",
                     (profile_id,))
    audit(conn, ctx, "profile.restore", target_kind="profile", target_id=profile_id, profile_id=profile_id,
          details={"binding_conflict": bool(proxy_taken or proxy_missing)})
    return get(conn, ctx, profile_id)


def list_snapshots(conn: psycopg.Connection, ctx: Ctx, profile_id: UUID, limit: int = 50) -> list[dict[str, Any]]:
    """Committed session revisions for one profile, newest first."""
    rbac.effective(conn, ctx, profile_id)
    limit = max(1, min(int(limit), 200))
    rows = conn.execute(
        """SELECT r.rev, r.snapshot_id, r.kind, r.committed_at, r.committed_by,
                  s.format, s.engine, s.engine_build_id, s.size, s.identity_version, s.status,
                  (p.head_session_rev = r.rev) AS is_head
           FROM session_revision r
           JOIN session_snapshot s ON s.snapshot_id = r.snapshot_id
           JOIN browser_profile p ON p.id = r.profile_id
           WHERE r.profile_id = %s
           ORDER BY r.rev DESC
           LIMIT %s""",
        (profile_id, limit),
    ).fetchall()
    return [dict(r) for r in rows]


def purge(conn: psycopg.Connection, ctx: Ctx, profile_id: UUID) -> None:
    """Permanently remove a trashed profile when it has no live runtime or immutable artifacts."""
    from .auth import revoke_operator_access

    rbac.require_admin_or_self_owned(conn, ctx, profile_id)
    row = conn.execute(
        "SELECT * FROM browser_profile WHERE id = %s AND workspace_id = %s AND deleted_at IS NOT NULL FOR UPDATE",
        (profile_id, ctx.workspace_id),
    ).fetchone()
    if row is None:
        raise NotFound("profile_not_found", "Không tìm thấy profile trong thùng rác.")
    if conn.execute("SELECT 1 FROM runtime WHERE profile_id = %s AND stop_confirmed_at IS NULL", (profile_id,)).fetchone():
        raise Conflict("profile_busy", "Profile vẫn còn phiên chưa xác nhận dừng.")
    if conn.execute(
        """SELECT 1 FROM operation_artifact a
           JOIN checkpoint_operation o ON o.operation_id = a.operation_id
           WHERE o.profile_id = %s""",
        (profile_id,),
    ).fetchone():
        raise Conflict(
            "purge_blocked_artifacts",
            "Profile đã có dữ liệu phiên bất biến (snapshot artifact) nên không thể xóa vĩnh viễn khỏi cơ sở dữ liệu.",
        )

    cookie_secrets = [
        r["secret_id"]
        for r in conn.execute("SELECT secret_id FROM cookie_import WHERE profile_id = %s", (profile_id,)).fetchall()
        if r["secret_id"] is not None
    ]
    cred_rows = conn.execute(
        """SELECT ac.password_secret_id, ac.totp_secret_id, ac.recovery_secret_id
           FROM account_credential ac
           JOIN account_ref ar ON ar.id = ac.account_ref_id
           WHERE ar.profile_id = %s""",
        (profile_id,),
    ).fetchall()
    secret_ids = set(cookie_secrets)
    for cr in cred_rows:
        for col in ("password_secret_id", "totp_secret_id", "recovery_secret_id"):
            if cr[col] is not None:
                secret_ids.add(cr[col])

    conn.execute("DELETE FROM cookie_import WHERE profile_id = %s", (profile_id,))
    conn.execute("DELETE FROM runtime_request WHERE profile_id = %s", (profile_id,))
    conn.execute(
        "DELETE FROM worker_command WHERE runtime_id IN (SELECT id FROM runtime WHERE profile_id = %s)",
        (profile_id,),
    )
    conn.execute("DELETE FROM profile_lease WHERE profile_id = %s", (profile_id,))
    conn.execute("DELETE FROM session_revision WHERE profile_id = %s", (profile_id,))
    conn.execute("DELETE FROM session_snapshot WHERE profile_id = %s", (profile_id,))
    conn.execute(
        "UPDATE checkpoint_operation SET source_operation_id = NULL "
        "WHERE profile_id = %s AND state = 'pending' AND source_operation_id IS NOT NULL",
        (profile_id,),
    )
    while conn.execute(
        "DELETE FROM checkpoint_operation c WHERE c.profile_id = %s "
        "AND NOT EXISTS (SELECT 1 FROM checkpoint_operation child WHERE child.source_operation_id = c.operation_id)",
        (profile_id,),
    ).rowcount:
        pass
    conn.execute("DELETE FROM runtime WHERE profile_id = %s", (profile_id,))
    conn.execute("DELETE FROM telegram_object WHERE profile_id = %s", (profile_id,))
    conn.execute(
        "DELETE FROM account_credential WHERE account_ref_id IN (SELECT id FROM account_ref WHERE profile_id = %s)",
        (profile_id,),
    )
    conn.execute("DELETE FROM account_ref WHERE profile_id = %s", (profile_id,))
    conn.execute("DELETE FROM login_status WHERE profile_id = %s", (profile_id,))
    conn.execute("DELETE FROM identity_version WHERE profile_id = %s", (profile_id,))
    if secret_ids:
        conn.execute("DELETE FROM secret WHERE id = ANY(%s)", (list(secret_ids),))
    grant_ops = conn.execute(
        "DELETE FROM permission_grant WHERE workspace_id = %s AND target_kind = 'profile' AND target_id = %s "
        "RETURNING operator_id",
        (ctx.workspace_id, profile_id),
    ).fetchall()
    for op_id in {r["operator_id"] for r in grant_ops}:
        revoke_operator_access(conn, ctx, op_id, "profile_purged")
    conn.execute("DELETE FROM browser_profile WHERE id = %s", (profile_id,))
    audit(conn, ctx, "profile.purge", target_kind="profile", target_id=profile_id, profile_id=profile_id,
          details={"name": row["name"], "engine": row["engine"]})


def empty_trash(conn: psycopg.Connection, ctx: Ctx) -> dict[str, Any]:
    """Purge all eligible trashed profiles in the workspace (or caller's own for staff), reporting any blocked items."""
    if ctx.is_admin:
        rows = conn.execute(
            "SELECT id, name FROM browser_profile WHERE workspace_id = %s AND deleted_at IS NOT NULL ORDER BY deleted_at",
            (ctx.workspace_id,),
        ).fetchall()
    else:
        rows = conn.execute(
            """SELECT id, name FROM browser_profile
               WHERE workspace_id = %s AND deleted_at IS NOT NULL AND created_by = %s AND assignee_id = %s
               ORDER BY deleted_at""",
            (ctx.workspace_id, ctx.operator_id, ctx.operator_id),
        ).fetchall()
    results = []
    for r in rows:
        try:
            with conn.transaction():
                purge(conn, ctx, r["id"])
            results.append({"id": r["id"], "name": r["name"], "ok": True})
        except ServiceError as e:
            results.append({"id": r["id"], "name": r["name"], "ok": False, "code": e.code, "message": e.message})
    ok = sum(1 for x in results if x["ok"])
    audit(conn, ctx, "profile.empty_trash", target_kind="workspace", target_id=ctx.workspace_id,
          details={"requested": len(rows), "purged": ok, "skipped": len(rows) - ok})
    return {"purged": ok, "skipped": len(rows) - ok, "results": results}


def overview(conn: psycopg.Connection, ctx: Ctx) -> dict[str, Any]:
    """Counts for the sidebar (quick views, folders, engines, platforms, tags) in
    a few grouped queries over the profiles this operator can see."""
    base = ["p.workspace_id = %(ws)s", "p.deleted_at IS NULL"]
    params: dict[str, Any] = {"ws": ctx.workspace_id, "op": ctx.operator_id}
    if not ctx.is_admin:
        base.append(rbac.VISIBLE_SQL)
    where = " WHERE " + " AND ".join(base)
    view_cols = ", ".join(f"count(*) FILTER (WHERE {sql}) AS {name}" for name, sql in VIEWS.items())
    views = conn.execute(f"SELECT {view_cols} FROM browser_profile p" + where, params).fetchone()
    groups = conn.execute(
        "SELECT g.id, g.name, count(p.id) AS n FROM profile_group g LEFT JOIN browser_profile p ON p.group_id = g.id"
        " AND p.deleted_at IS NULL" + ("" if ctx.is_admin else " AND " + rbac.VISIBLE_SQL)
        + " WHERE g.workspace_id = %(ws)s GROUP BY g.id ORDER BY lower(g.name)", params).fetchall()
    ungrouped = conn.execute("SELECT count(*) AS n FROM browser_profile p" + where + " AND p.group_id IS NULL",
                             params).fetchone()["n"]
    engines = conn.execute("SELECT p.engine, count(*) AS n FROM browser_profile p" + where + " GROUP BY p.engine",
                           params).fetchall()
    platforms = conn.execute(
        "SELECT r.platform, count(DISTINCT p.id) AS n FROM browser_profile p JOIN account_ref r ON r.profile_id = p.id"
        " AND r.unbound_at IS NULL" + where + " GROUP BY r.platform ORDER BY n DESC LIMIT 20", params).fetchall()
    tags = conn.execute(
        "SELECT t AS tag, count(*) AS n FROM browser_profile p, unnest(p.tags) t" + where
        + " GROUP BY t ORDER BY n DESC, t LIMIT 50", params).fetchall()
    if ctx.is_admin:
        trash = conn.execute("SELECT count(*) AS n FROM browser_profile WHERE workspace_id = %s AND deleted_at IS NOT NULL",
                             (ctx.workspace_id,)).fetchone()["n"]
    else:
        trash = conn.execute(
            """SELECT count(*) AS n FROM browser_profile
               WHERE workspace_id = %s AND deleted_at IS NOT NULL AND created_by = %s AND assignee_id = %s""",
            (ctx.workspace_id, ctx.operator_id, ctx.operator_id),
        ).fetchone()["n"]
    return {
        "views": dict(views),
        "groups": [{"id": g["id"], "name": g["name"], "count": g["n"]} for g in groups],
        "ungrouped": ungrouped,
        "engines": {e["engine"]: e["n"] for e in engines},
        "platforms": [{"platform": r["platform"], "count": r["n"]} for r in platforms],
        "tags": [{"tag": r["tag"], "count": r["n"]} for r in tags],
        "trash": trash,
    }


BULK_ACTIONS = ("move_group", "add_tags", "remove_tags", "set_assignee", "delete", "restore", "purge")
MAX_BULK = 100


def bulk(conn: psycopg.Connection, ctx: Ctx, ids: list[UUID], action: str, params: dict[str, Any]) -> dict[str, Any]:
    """Apply one action to up to 100 profiles. Each row runs in its own savepoint,
    so one refusal does not undo the others; the result lists every row."""
    if action not in BULK_ACTIONS:
        raise ServiceError("bad_bulk_action", "Thao tác hàng loạt không hợp lệ.")
    ids = list(dict.fromkeys(ids))
    if not ids:
        raise ServiceError("bulk_empty", "Chưa chọn profile nào.")
    if len(ids) > MAX_BULK:
        raise ServiceError("bulk_too_many", f"Tối đa {MAX_BULK} profile mỗi lần.")
    if (
        action == "move_group"
        and params.get("group_id")
        and not conn.execute(
            "SELECT 1 FROM profile_group WHERE id = %s AND workspace_id = %s",
            (params["group_id"], ctx.workspace_id),
        ).fetchone()
    ):
        raise NotFound("group_not_found", "Không tìm thấy thư mục.")
    tags = sorted({t.strip()[:40] for t in params.get("tags") or [] if t and t.strip()})[:20]
    if action in ("add_tags", "remove_tags") and not tags:
        raise ServiceError("bulk_no_tags", "Nhập ít nhất một tag.")
    results = []
    for pid in ids:
        try:
            with conn.transaction():
                if action == "move_group":
                    update(conn, ctx, pid, {"group_id": params.get("group_id")})
                elif action == "set_assignee":
                    update(conn, ctx, pid, {"assignee_id": params.get("assignee_id")})
                elif action in ("add_tags", "remove_tags"):
                    current = get(conn, ctx, pid)["tags"]
                    new = sorted(set(current) | set(tags)) if action == "add_tags" else [t for t in current if t not in tags]
                    update(conn, ctx, pid, {"tags": new})
                elif action == "delete":
                    delete(conn, ctx, pid)
                elif action == "restore":
                    restore(conn, ctx, pid)
                elif action == "purge":
                    purge(conn, ctx, pid)
            results.append({"id": pid, "ok": True})
        except ServiceError as e:
            results.append({"id": pid, "ok": False, "code": e.code, "message": e.message})
    ok = sum(1 for r in results if r["ok"])
    audit(conn, ctx, "profile.bulk", details={"action": action, "requested": len(ids), "ok": ok,
                                              "failed": len(ids) - ok})
    return {"action": action, "ok": ok, "failed": len(ids) - ok, "results": results}
