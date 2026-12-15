"""Lossless full-profile export & import (.phprofile bundle).

Exports a closed, ready profile into a portable `.phprofile` archive (optionally
AES-256-GCM passphrase-encrypted) containing:
- `manifest.json`: profile config, immutable canonical identity, optional proxy config
- `session.tar`: verified full snapshot with sanitized `.ph-snapshot.json` and
  portable `ph-cookies.json` (`machine="__imported__"`) so Windows DPAPI-bound cookie
  stores on the source PC are cleanly replaced on any destination PC
- `extra_cookies.json`: optional overlay checkpoint cookies newer than the full snapshot
"""

from __future__ import annotations

import hashlib
import io
import json
import os
import posixpath
import re
import tarfile
import zipfile
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import UUID

import psycopg
from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC
from psycopg.types.json import Jsonb

from .. import engines
from ..agent.restore import RestoreRefused, open_verified, plan_restore
from ..coordinator import core, initial, pipeline, placement
from ..coordinator.client import DbCoordinator
from ..coordinator.identity import load_identity, store_identity
from ..coordinator.store import Quarantine
from ..engines.contract import Identity
from ..runtime.portable import FILE as PORTABLE_COOKIES, FORMAT as PORTABLE_FORMAT
from ..runtime.runner import CLEAN_MARKER
from ..runtime.snapshot import MANIFEST as SNAPSHOT_MANIFEST, MAX_BYTES, MAX_FILES, STAGING
from . import cookies as cookies_service
from . import fingerprints, profiles, proxies, rbac
from .common import Conflict, Ctx, NotFound, ServiceError, _key, audit, read_secret

BUNDLE_FORMAT = "ph-profile-bundle/v1"
ENC_MAGIC = b"PHPF1\x01"
PBKDF2_ITERS = 200_000
MAX_BUNDLE_BYTES = 512 * 1024 * 1024  # 512 MB


def _derive_key(passphrase: str, salt: bytes) -> bytes:
    kdf = PBKDF2HMAC(
        algorithm=hashes.SHA256(),
        length=32,
        salt=salt,
        iterations=PBKDF2_ITERS,
    )
    return kdf.derive(passphrase.encode("utf-8"))


def _encrypt_bundle(data: bytes, passphrase: str) -> bytes:
    salt = os.urandom(16)
    nonce = os.urandom(12)
    key = _derive_key(passphrase, salt)
    ct = AESGCM(key).encrypt(nonce, data, ENC_MAGIC)
    return ENC_MAGIC + salt + nonce + ct


def _decrypt_bundle(raw: bytes, passphrase: str | None) -> bytes:
    if not raw.startswith(ENC_MAGIC):
        return raw
    if not passphrase:
        raise ServiceError("passphrase_required", "File này được bảo vệ bằng mật khẩu. Nhập mật khẩu để giải mã.")
    if len(raw) < len(ENC_MAGIC) + 16 + 12 + 16:
        raise ServiceError("bad_bundle", "File .phprofile bị hỏng hoặc không hợp lệ.")
    off = len(ENC_MAGIC)
    salt = raw[off : off + 16]
    nonce = raw[off + 16 : off + 28]
    ct = raw[off + 28 :]
    key = _derive_key(passphrase, salt)
    try:
        return AESGCM(key).decrypt(nonce, ct, ENC_MAGIC)
    except InvalidTag:
        raise ServiceError("bad_passphrase", "Sai mật khẩu giải mã hoặc file bị hỏng.") from None


def _safe_rel_path(name: str) -> str:
    norm = posixpath.normpath(name.replace("\\", "/")).lstrip("/")
    if not norm or norm == "." or norm.startswith("..") or "/../" in norm:
        raise ServiceError("bad_bundle", f"Đường dẫn trong snapshot không hợp lệ: {name}")
    return norm


def _rewrite_session_tar(
    tar_bytes: bytes,
    *,
    engine: str,
    build_id: str,
    snapshot_format: str,
    identity_checksum: str,
    mark_imported_cookies: bool = True,
) -> tuple[bytes, dict[str, Any]]:
    """Validate, sanitize, and re-manifest a full session tar for portable import."""
    entries: list[tuple[str, bool, bytes, int]] = []
    file_count = 0
    total_bytes = 0
    has_portable_cookies = False
    cookie_count = 0

    try:
        with tarfile.open(fileobj=io.BytesIO(tar_bytes), mode="r:*") as src:
            for member in src:
                if not (member.isfile() or member.isdir()):
                    raise ServiceError("bad_bundle", f"Snapshot chứa thành phần không hợp lệ: {member.name}")
                rel = _safe_rel_path(member.name)
                top = rel.split("/")[0]
                if top in (STAGING, SNAPSHOT_MANIFEST, CLEAN_MARKER):
                    continue
                if member.isfile():
                    file_count += 1
                    if file_count > MAX_FILES:
                        raise ServiceError("bundle_too_large", "Snapshot vượt quá số lượng file cho phép.")
                    extracted = src.extractfile(member)
                    data = extracted.read() if extracted else b""
                    if rel == PORTABLE_COOKIES and mark_imported_cookies:
                        try:
                            doc = json.loads(data.decode("utf-8"))
                            if isinstance(doc, dict) and isinstance(doc.get("cookies"), list):
                                has_portable_cookies = True
                                cookie_count = len(doc["cookies"])
                                doc["machine"] = "__imported__"
                                data = json.dumps(doc, ensure_ascii=False).encode("utf-8")
                        except (UnicodeDecodeError, ValueError):
                            pass
                    total_bytes += len(data)
                    if total_bytes > MAX_BYTES or total_bytes > MAX_BUNDLE_BYTES:
                        raise ServiceError("bundle_too_large", "Dữ liệu snapshot vượt quá giới hạn cho phép.")
                    entries.append((rel, False, data, member.mode or 0o600))
                else:
                    entries.append((rel, True, b"", member.mode or 0o700))
    except tarfile.TarError as exc:
        raise ServiceError("bad_bundle", f"Không đọc được dữ liệu phiên trong file: {exc}") from None

    entries.sort(key=lambda item: item[0])
    digest = hashlib.sha256()
    out_buf = io.BytesIO()
    with tarfile.open(fileobj=out_buf, mode="w|", format=tarfile.PAX_FORMAT) as dst:
        for rel, is_dir, data, mode in entries:
            info = tarfile.TarInfo(rel)
            info.uid = info.gid = 0
            info.uname = info.gname = ""
            if is_dir:
                info.type = tarfile.DIRTYPE
                info.mode = 0o700
                dst.addfile(info)
            else:
                info.type = tarfile.REGTYPE
                info.mode = mode & 0o777 or 0o600
                info.size = len(data)
                digest.update(rel.encode() + b"\0" + hashlib.sha256(data).digest())
                dst.addfile(info, io.BytesIO(data))

        manifest = {
            "engine": engine,
            "build": build_id,
            "format": snapshot_format,
            "files": file_count,
            "bytes": total_bytes,
            "content_sha256": digest.hexdigest(),
            "identity_checksum": identity_checksum,
            "source": "bundle_import",
        }
        blob = json.dumps(manifest, sort_keys=True).encode("utf-8")
        minfo = tarfile.TarInfo(SNAPSHOT_MANIFEST)
        minfo.mode = 0o600
        minfo.size = len(blob)
        dst.addfile(minfo, io.BytesIO(blob))

    return out_buf.getvalue(), {
        "files": file_count,
        "bytes": total_bytes,
        "content_sha256": manifest["content_sha256"],
        "has_portable_cookies": has_portable_cookies,
        "cookie_count": cookie_count,
    }


def _safe_filename(name: str) -> str:
    cleaned = re.sub(r"[^\w\-. ]+", "-", name, flags=re.UNICODE).strip(" ._-")
    return (cleaned[:60] or "profile") + ".phprofile"


def export_bundle(
    conn: psycopg.Connection,
    ctx: Ctx,
    profile_id: UUID,
    store: Any,
    *,
    include_proxy: bool = False,
    passphrase: str | None = None,
) -> tuple[bytes, str, dict[str, Any]]:
    """Export a closed, ready profile into a portable `.phprofile` bundle."""
    if not rbac.effective(conn, ctx, profile_id).can_export_session:
        raise rbac.Forbidden(
            "permission_denied",
            "Bạn không có quyền xuất trọn gói profile này.",
            action="contact_admin",
        )
    profile = conn.execute(
        "SELECT * FROM browser_profile WHERE id = %s AND workspace_id = %s AND deleted_at IS NULL",
        (profile_id, ctx.workspace_id),
    ).fetchone()
    if profile is None:
        raise NotFound("profile_not_found", "Không tìm thấy profile.")
    if placement.live_runtime(conn, profile_id) is not None:
        raise Conflict("profile_open", "Đóng profile trước khi xuất trọn gói.", action="close_first")
    if profile["lifecycle_state"] != "ready":
        raise Conflict("profile_not_ready", "Chỉ xuất trọn gói khi profile đang ở trạng thái Sẵn sàng.")
    if store is None:
        raise ServiceError("store_unavailable", "Máy chủ chưa cấu hình kho dữ liệu snapshot.")

    identity_canon, identity_checksum, identity_version = load_identity(conn, profile_id)
    try:
        plan = plan_restore(conn, profile_id)
    except RestoreRefused as exc:
        raise ServiceError("no_saved_session", f"Chưa có phiên đã lưu: {exc}") from None

    master_key = _key()
    session_tar: bytes | None = None
    session_meta: dict[str, Any] = {"kind": "empty", "files": 0, "bytes": 0, "cookie_count": 0}

    if plan.full["format"] != core.INITIAL_FORMAT:
        raw_tar = open_verified(
            store.get(plan.full["object_key"]),
            plan.full,
            master_key=master_key,
            workspace_id=profile["workspace_id"],
            profile_id=profile_id,
            identity_version=identity_version,
        )
        session_tar, meta = _rewrite_session_tar(
            raw_tar,
            engine=profile["engine"],
            build_id=profile["engine_build_id"],
            snapshot_format=plan.full_format,
            identity_checksum=identity_checksum,
            mark_imported_cookies=True,
        )
        session_meta = {"kind": "full", **meta}

    extra_cookies: list[dict[str, Any]] = []
    if plan.overlay is not None:
        raw_overlay = open_verified(
            store.get(plan.overlay["object_key"]),
            plan.overlay,
            master_key=master_key,
            workspace_id=profile["workspace_id"],
            profile_id=profile_id,
            identity_version=identity_version,
        )
        overlay_doc = json.loads(raw_overlay.decode("utf-8"))
        extra_cookies = list((overlay_doc.get("state") or {}).get("cookies") or [])

    proxy_doc: dict[str, Any] | None = None
    if include_proxy and profile["proxy_id"] is not None:
        px = conn.execute(
            "SELECT * FROM proxy WHERE id = %s AND workspace_id = %s AND deleted_at IS NULL",
            (profile["proxy_id"], ctx.workspace_id),
        ).fetchone()
        if px is not None:
            pw = (
                read_secret(conn, px["password_secret_id"], "proxy_password", master_key)
                if px["password_secret_id"]
                else None
            )
            proxy_doc = {
                "label": px["label"],
                "protocol": px["protocol"],
                "host": px["host"],
                "port": px["port"],
                "username": px["username"],
                "password": pw,
                "exit_policy": px["exit_policy"],
                "kind": px.get("kind") or "unknown",
                "rotation": px.get("rotation") or "static",
                "provider": px.get("provider") or "",
                "expected_country": px.get("expected_country"),
            }

    manifest = {
        "format": BUNDLE_FORMAT,
        "exported_at": datetime.now(UTC).isoformat(),
        "profile": {
            "name": profile["name"],
            "engine": profile["engine"],
            "engine_build_id": profile["engine_build_id"],
            "target_os": profile["target_os"],
            "runtime_mode": profile["runtime_mode"],
            "allow_direct_egress": bool(profile.get("allow_direct_egress")),
            "roaming": bool(profile.get("roaming")),
            "allow_host_drift": bool(profile.get("allow_host_drift")),
            "tags": list(profile.get("tags") or []),
            "note": profile.get("note") or "",
            "start_urls": list(profile.get("start_urls") or []),
            "identity_request": profile.get("identity_request") or {},
        },
        "identity": identity_canon,
        "identity_checksum": identity_checksum,
        "snapshot_format": plan.full_format,
        "session": session_meta,
        "extra_cookies_count": len(extra_cookies),
        "proxy": proxy_doc,
    }

    zip_buf = io.BytesIO()
    with zipfile.ZipFile(zip_buf, mode="w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        zf.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2))
        if session_tar is not None:
            zf.writestr("session.tar", session_tar)
        if extra_cookies:
            zf.writestr("extra_cookies.json", json.dumps(extra_cookies, ensure_ascii=False))

    out_bytes = zip_buf.getvalue()
    pw_clean = (passphrase or "").strip()
    if pw_clean:
        out_bytes = _encrypt_bundle(out_bytes, pw_clean)

    audit(
        conn,
        ctx,
        "profile.export_bundle",
        target_kind="profile",
        target_id=profile_id,
        profile_id=profile_id,
        details={
            "include_proxy": include_proxy and proxy_doc is not None,
            "encrypted": bool(pw_clean),
            "session_kind": session_meta["kind"],
            "cookie_count": session_meta.get("cookie_count", 0) + len(extra_cookies),
        },
    )
    return out_bytes, _safe_filename(profile["name"]), {
        "session": session_meta,
        "extra_cookies": len(extra_cookies),
        "proxy_included": proxy_doc is not None,
        "encrypted": bool(pw_clean),
    }


def _unique_profile_name(conn: psycopg.Connection, workspace_id: UUID, requested: str, *, explicit: bool) -> str:
    base = (requested or "").strip()[:110] or "Profile nhập"
    exists = lambda n: bool(
        conn.execute(
            "SELECT 1 FROM browser_profile WHERE workspace_id = %s AND lower(name) = lower(%s) AND deleted_at IS NULL",
            (workspace_id, n),
        ).fetchone()
    )
    if not exists(base):
        return base
    if explicit:
        raise Conflict("name_taken", "Tên profile đã tồn tại.")
    candidate = f"{base[:108]} (nhập)"
    if not exists(candidate):
        return candidate
    idx = 2
    while idx < 500:
        candidate = f"{base[:100]} (nhập {idx})"
        if not exists(candidate):
            return candidate
        idx += 1
    raise Conflict("name_taken", "Không tìm được tên profile trống.")


def _resolve_desktop_worker(
    conn: psycopg.Connection,
    ctx: Ctx,
    target_os: str,
    requested_worker_id: str | None,
) -> str:
    if requested_worker_id:
        row = conn.execute(
            """SELECT w.id, w.host_os, w.owner_operator_id, o.workspace_id, o.role AS owner_role
               FROM worker w JOIN operator o ON o.id = w.owner_operator_id
               WHERE w.id = %s""",
            (requested_worker_id,),
        ).fetchone()
        if row is None or row["workspace_id"] != ctx.workspace_id:
            raise ServiceError("bad_home_machine", "Không tìm thấy máy chạy được chọn.")
        if not ctx.is_admin and row["owner_operator_id"] != ctx.operator_id:
            raise rbac.Forbidden("not_your_machine", "Chỉ nhập profile lên máy của chính bạn.")
        if row["host_os"] != target_os:
            raise ServiceError(
                "machine_os_mismatch",
                f"Máy nhận phải chạy cùng hệ điều hành {target_os} với profile.",
            )
        return row["id"]

    if ctx.is_admin:
        row = conn.execute(
            """SELECT w.id FROM worker w JOIN operator o ON o.id = w.owner_operator_id
               WHERE o.workspace_id = %s AND w.host_os = %s
               ORDER BY (w.owner_operator_id = %s) DESC, (w.state = 'online') DESC, w.last_seen_at DESC
               LIMIT 1""",
            (ctx.workspace_id, target_os, ctx.operator_id),
        ).fetchone()
    else:
        row = conn.execute(
            """SELECT w.id FROM worker w JOIN operator o ON o.id = w.owner_operator_id
               WHERE o.workspace_id = %s AND w.host_os = %s
                 AND w.owner_operator_id = %s
               ORDER BY (w.state = 'online') DESC, w.last_seen_at DESC
               LIMIT 1""",
            (ctx.workspace_id, target_os, ctx.operator_id),
        ).fetchone()
    if row is None:
        raise ServiceError(
            "no_home_machine",
            f"Chưa có máy chạy {target_os} nào trong hệ thống để nhận profile desktop.",
        )
    return row["id"]


def _import_proxy_if_wanted(
    conn: psycopg.Connection,
    ctx: Ctx,
    proxy_doc: dict[str, Any] | None,
    warnings: list[str],
) -> UUID | None:
    if not proxy_doc or not isinstance(proxy_doc, dict):
        return None
    protocol = str(proxy_doc.get("protocol") or "").lower()
    host = str(proxy_doc.get("host") or "").strip()
    port = proxy_doc.get("port")
    username = proxy_doc.get("username")
    password = proxy_doc.get("password")
    if not protocol or not host or not port:
        return None

    existing = conn.execute(
        """SELECT x.id, bp.id AS used_by
           FROM proxy x
           LEFT JOIN browser_profile bp ON bp.proxy_id = x.id AND bp.deleted_at IS NULL
           WHERE x.workspace_id = %s AND x.deleted_at IS NULL
             AND x.protocol = %s AND x.host = %s AND x.port = %s
             AND coalesce(x.username, '') = coalesce(%s, '')
           LIMIT 1""",
        (ctx.workspace_id, protocol, host, int(port), username),
    ).fetchone()
    if existing is not None:
        if existing["used_by"] is None:
            return existing["id"]
        warnings.append(f"Proxy {protocol}://{host}:{port} đang gắn cho profile khác nên chưa gắn tự động.")
        return None

    auth_part = ""
    if username:
        auth_part = f"{username}:{password or ''}@" if password is not None else f"{username}@"
    text = f"{protocol}://{auth_part}{host}:{int(port)}"
    try:
        created = proxies.create(
            conn,
            ctx,
            {
                "text": text,
                "label": proxy_doc.get("label") or f"{host}:{port}",
                "exit_policy": proxy_doc.get("exit_policy") or "static_ip",
                "kind": proxy_doc.get("kind") or "unknown",
                "rotation": proxy_doc.get("rotation") or "static",
                "provider": proxy_doc.get("provider") or "",
                "expected_country": proxy_doc.get("expected_country"),
            },
        )
        return UUID(str(created["id"]))
    except ServiceError as exc:
        warnings.append(f"Không thể nhập proxy ({exc.message}); profile được nhập không kèm proxy.")
        return None


def import_bundle(
    tx: Any,
    ctx: Ctx,
    raw_bytes: bytes,
    store: Any,
    quarantine_dir: Path,
    master_key: bytes,
    *,
    passphrase: str | None = None,
    name: str | None = None,
    home_worker_id: str | None = None,
    group_id: UUID | None = None,
    import_proxy: bool = True,
    allow_direct_egress: bool | None = None,
) -> dict[str, Any]:
    """Import a `.phprofile` bundle into the workspace as a ready profile with full state."""
    if store is None:
        raise ServiceError("store_unavailable", "Máy chủ chưa cấu hình kho dữ liệu snapshot.")
    if not raw_bytes:
        raise ServiceError("bad_bundle", "File .phprofile trống.")
    if len(raw_bytes) > MAX_BUNDLE_BYTES:
        raise ServiceError("bundle_too_large", "File .phprofile vượt quá giới hạn 512 MB.")

    zip_bytes = _decrypt_bundle(raw_bytes, (passphrase or "").strip() or None)
    try:
        with zipfile.ZipFile(io.BytesIO(zip_bytes), mode="r") as zf:
            names = set(zf.namelist())
            if "manifest.json" not in names:
                raise ServiceError("bad_bundle", "File .phprofile thiếu manifest.json.")
            manifest = json.loads(zf.read("manifest.json").decode("utf-8"))
            session_tar_raw = zf.read("session.tar") if "session.tar" in names else None
            extra_cookies_raw = zf.read("extra_cookies.json") if "extra_cookies.json" in names else None
    except (zipfile.BadZipFile, UnicodeDecodeError, ValueError) as exc:
        raise ServiceError("bad_bundle", f"Không đọc được file .phprofile: {exc}") from None

    if not isinstance(manifest, dict) or manifest.get("format") != BUNDLE_FORMAT:
        raise ServiceError("bad_bundle", "Định dạng file .phprofile không được hỗ trợ.")

    p_meta = manifest.get("profile") or {}
    engine = str(p_meta.get("engine") or "")
    build_id = str(p_meta.get("engine_build_id") or "")
    target_os = str(p_meta.get("target_os") or "")
    runtime_mode = str(p_meta.get("runtime_mode") or "desktop")
    if runtime_mode not in ("desktop", "server"):
        raise ServiceError("bad_bundle", "runtime_mode trong file không hợp lệ.")

    try:
        ident = Identity.from_canonical(manifest.get("identity") or {})
        engines.get_provider(engine).validate_identity(ident)
    except Exception as exc:
        raise ServiceError("bad_bundle", f"Fingerprint trong file không hợp lệ: {exc}") from None

    if manifest.get("identity_checksum") and ident.checksum != manifest["identity_checksum"]:
        raise ServiceError("bad_bundle", "Checksum fingerprint trong file không khớp.")

    canon_ident = ident.canonical()
    warnings: list[str] = []
    explicit_name = bool(name and name.strip())
    pid: UUID
    op_r0: UUID
    snapshot_format: str
    proxy_imported = False

    with tx() as conn:
        eb = conn.execute(
            "SELECT id, browser_version, snapshot_format FROM engine_build WHERE id = %s AND engine = %s",
            (build_id, engine),
        ).fetchone()
        if eb is None:
            raise ServiceError(
                "engine_build_missing",
                f"Hệ thống chưa có bản engine {build_id} ({engine}).",
            )
        snapshot_format = eb["snapshot_format"]

        if conn.execute(
            "SELECT 1 FROM identity_version WHERE identity_hash = %s AND is_current",
            (ident.checksum,),
        ).fetchone():
            warnings.append(
                "Hệ thống đang có profile khác dùng cùng fingerprint; profile nhập mới vẫn giữ nguyên fingerprint và tách riêng dữ liệu phiên."
            )

        if group_id is not None and not conn.execute(
            "SELECT 1 FROM profile_group WHERE id = %s AND workspace_id = %s",
            (group_id, ctx.workspace_id),
        ).fetchone():
            raise NotFound("group_not_found", "Không tìm thấy thư mục.")

        final_name = _unique_profile_name(
            conn,
            ctx.workspace_id,
            name if explicit_name else str(p_meta.get("name") or "Profile nhập"),
            explicit=explicit_name,
        )

        worker_id = (
            _resolve_desktop_worker(conn, ctx, target_os, home_worker_id)
            if runtime_mode == "desktop"
            else None
        )

        req = dict(p_meta.get("identity_request") or {})
        req.setdefault("target_os", ident.target_os)
        req.setdefault("locale", ident.locale)
        req.setdefault("timezone", ident.timezone)

        wanted_seed = req.get("seed")
        seed_taken = (
            wanted_seed is not None
            and conn.execute(
                "SELECT 1 FROM browser_profile WHERE workspace_id = %s AND fingerprint_seed = %s",
                (ctx.workspace_id, int(wanted_seed)),
            ).fetchone()
            is not None
        )
        seed = fingerprints.draw_seed(conn, ctx.workspace_id) if (wanted_seed is None or seed_taken) else int(wanted_seed)
        req["seed"] = seed

        proxy_id = _import_proxy_if_wanted(conn, ctx, manifest.get("proxy"), warnings) if import_proxy else None
        proxy_imported = proxy_id is not None
        direct = bool(p_meta.get("allow_direct_egress")) if allow_direct_egress is None else bool(allow_direct_egress)
        if proxy_id is not None:
            direct = False
        elif not direct and import_proxy and manifest.get("proxy") is None:
            direct = bool(p_meta.get("allow_direct_egress"))

        tags = sorted({str(t).strip()[:40] for t in (p_meta.get("tags") or []) if str(t).strip()})[:20]
        note = str(p_meta.get("note") or "")[:4000]
        start_urls = profiles.check_start_urls(list(p_meta.get("start_urls") or []))

        row = conn.execute(
            """INSERT INTO browser_profile (
                   workspace_id, name, group_id, tags, note, assignee_id, engine,
                   engine_build_id, target_os, identity_request, proxy_id, start_urls,
                   runtime_mode, home_worker_id, fingerprint_seed, allow_direct_egress, roaming,
                   allow_host_drift, lifecycle_state, pending_operation, state_reason, created_by
               )
               VALUES (
                   %s, %s, %s, %s, %s, %s, %s,
                   %s, %s, %s, %s, %s,
                   %s, %s, %s, %s, %s,
                   %s, 'maintenance', 'initial', 'importing_bundle', %s
               )
               RETURNING id""",
            (
                ctx.workspace_id,
                final_name,
                group_id,
                tags,
                note,
                ctx.operator_id,
                engine,
                build_id,
                target_os,
                Jsonb(req),
                proxy_id,
                start_urls,
                runtime_mode,
                worker_id,
                seed,
                direct,
                bool(p_meta.get("roaming")) and runtime_mode == "desktop",
                bool(p_meta.get("allow_host_drift")) and engine == "shardx_chromium" and ctx.is_admin,
                ctx.operator_id,
            ),
        ).fetchone()
        pid = row["id"]
        store_identity(conn, pid, 1, canon_ident, reason="create", created_by=ctx.operator_id)
        fingerprints.publish(conn, pid, canon_ident, eb["browser_version"])
        op_r0, _ = core.begin_maintenance(conn, pid, "initial")

    initial.commit_r0(tx, store, quarantine_dir, master_key, pid, op_r0)

    session_imported = False
    if session_tar_raw is not None:
        clean_tar, _meta = _rewrite_session_tar(
            session_tar_raw,
            engine=engine,
            build_id=build_id,
            snapshot_format=snapshot_format,
            identity_checksum=ident.checksum,
            mark_imported_cookies=True,
        )
        with tx() as conn:
            op_imp, _ = core.begin_maintenance(conn, pid, "import")
        pipeline.export_and_commit(
            DbCoordinator(tx),
            store,
            Quarantine(quarantine_dir),
            master_key=master_key,
            workspace_id=ctx.workspace_id,
            profile_id=pid,
            operation_id=op_imp,
            plaintext=clean_tar,
            fmt=snapshot_format,
            engine=engine,
            engine_build_id=build_id,
            identity_version=1,
        )
        session_imported = True

    if extra_cookies_raw is not None:
        try:
            extra_list = json.loads(extra_cookies_raw.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            extra_list = []
        if isinstance(extra_list, list) and extra_list:
            with tx() as conn:
                cookies_service.import_cookies(conn, ctx, pid, json.dumps(extra_list))

    with tx() as conn:
        conn.execute(
            "UPDATE browser_profile SET state_reason = NULL WHERE id = %s AND lifecycle_state = 'ready'",
            (pid,),
        )
        audit(
            conn,
            ctx,
            "profile.import_bundle",
            target_kind="profile",
            target_id=pid,
            profile_id=pid,
            details={
                "source_name": p_meta.get("name"),
                "engine": engine,
                "session_imported": session_imported,
                "proxy_imported": proxy_imported,
                "warnings": warnings,
            },
        )
        detail = profiles.get(conn, ctx, pid)

    return {
        "profile": detail,
        "warnings": warnings,
        "session_imported": session_imported,
        "proxy_imported": proxy_imported,
    }
