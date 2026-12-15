"""Telegram Cloud Storage backend (MTProto QR Login + 1.9 GB chunking + retention pruning).

Stores encrypted profile snapshots as Telegram documents in Saved Messages (`me`)
or a private channel/group, with:
- Telethon MTProto QR Login (including optional 2FA password);
- Automatic splitting/reassembly for blobs > 1.9 GB;
- Retention pruning (`keep_versions`) that never deletes the current `head_session_rev`
  or any pending operation artifact;
- `HybridObjectStore`: wraps S3/Local fallback so existing S3 snapshots keep reading
  seamlessly while new snapshots route to Telegram when `backend = 'telegram'`.
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import hmac
import io
import re
import threading
import time
from concurrent.futures import Future
from dataclasses import dataclass
from typing import Any
from urllib.parse import quote
from uuid import UUID, uuid4

import psycopg
from psycopg.rows import dict_row

from ..coordinator.store import LocalObjectStore, StoreError
from . import rbac
from .common import Ctx, ServiceError, audit, delete_secret, read_secret, store_secret

DEFAULT_CHUNK_SIZE = 1_900_000_000  # 1.9 GB
_KEY_RE = re.compile(
    r"^ws/(?P<ws>[0-9a-f-]{36})/profiles/(?P<pid>[0-9a-f-]{36})/snapshots/(?P<sid>[0-9a-f-]{36})\.enc$"
)


# --- dedicated asyncio loop for Telethon ------------------------------------


class _TgLoop:
    def __init__(self) -> None:
        self._loop: asyncio.AbstractEventLoop | None = None
        self._ready = threading.Event()
        self._lock = threading.Lock()
        self._clients: dict[str, Any] = {}
        self._client_locks: dict[str, asyncio.Lock] = {}
        self._transfer_sem: asyncio.Semaphore | None = None

    def _ensure(self) -> asyncio.AbstractEventLoop:
        with self._lock:
            if self._loop is None:
                t = threading.Thread(target=self._run_loop, name="ph-telegram-mtproto", daemon=True)
                t.start()
                self._ready.wait(timeout=10)
            assert self._loop is not None
            return self._loop

    def _run_loop(self) -> None:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        self._loop = loop
        self._ready.set()
        loop.run_forever()

    def transfer_sem(self) -> asyncio.Semaphore:
        if self._transfer_sem is None:
            self._transfer_sem = asyncio.Semaphore(4)
        return self._transfer_sem

    async def get_client(self, api_id: int, api_hash: str, session_str: str) -> tuple[str, Any]:
        from telethon import TelegramClient
        from telethon.sessions import StringSession

        key = f"{api_id}:{hashlib.sha256(session_str.encode('utf-8')).hexdigest()[:24]}"
        lock = self._client_locks.setdefault(key, asyncio.Lock())
        async with lock:
            client = self._clients.get(key)
            if client is not None:
                try:
                    if client.is_connected():
                        return key, client
                except Exception:
                    pass
                with contextlib.suppress(Exception):
                    await client.disconnect()
                self._clients.pop(key, None)
            client = TelegramClient(StringSession(session_str), api_id, api_hash, loop=self._ensure())
            await client.connect()
            self._clients[key] = client
            return key, client

    async def reset_client(self, key: str) -> None:
        lock = self._client_locks.setdefault(key, asyncio.Lock())
        async with lock:
            client = self._clients.pop(key, None)
            if client is not None:
                with contextlib.suppress(Exception):
                    await client.disconnect()

    def submit(self, coro: Any) -> Future[Any]:
        return asyncio.run_coroutine_threadsafe(coro, self._ensure())

    def run(self, coro: Any, timeout: float = 120.0) -> Any:
        return self.submit(coro).result(timeout=timeout)


_TG_LOOP = _TgLoop()


# --- pure helpers -----------------------------------------------------------


def split_chunks(data: bytes, chunk_size: int = DEFAULT_CHUNK_SIZE) -> list[bytes]:
    if chunk_size <= 0:
        raise ValueError("chunk_size must be positive")
    if not data:
        return [b""]
    return [data[i : i + chunk_size] for i in range(0, len(data), chunk_size)]


def parse_key_ids(key: str) -> tuple[UUID | None, UUID | None, UUID | None]:
    m = _KEY_RE.match(key or "")
    if not m:
        return None, None, None
    return UUID(m.group("ws")), UUID(m.group("pid")), UUID(m.group("sid"))


def sign_blob_params(master_key: bytes, method: str, key: str, exp: int) -> str:
    msg = f"{method.lower()}|{key}|{int(exp)}".encode("utf-8")
    return hmac.new(master_key, msg, hashlib.sha256).hexdigest()


def verify_blob_sig(master_key: bytes, method: str, key: str, exp: int, sig: str) -> bool:
    if not sig or int(exp) < int(time.time()):
        return False
    expected = sign_blob_params(master_key, method, key, int(exp))
    return hmac.compare_digest(expected, sig)


# --- QR Login state machine -------------------------------------------------


@dataclass
class _QrSession:
    login_id: str
    workspace_id: UUID
    operator_id: UUID
    api_id: int
    api_hash: str
    client: Any
    qr_url: str = ""
    status: str = "waiting_scan"  # waiting_scan | password_required | connected | expired | error
    error: str | None = None
    session_str: str | None = None
    user_id: int | None = None
    username: str | None = None
    display_name: str | None = None
    persisted: bool = False
    created_at: float = 0.0
    password_event: asyncio.Event | None = None
    password_value: str | None = None


_QR_SESSIONS: dict[str, _QrSession] = {}
_QR_LOCK = threading.Lock()


def _cleanup_old_qr() -> None:
    now = time.time()
    with _QR_LOCK:
        stale = [k for k, v in _QR_SESSIONS.items() if now - v.created_at > 600]
        for k in stale:
            _QR_SESSIONS.pop(k, None)


def _display_name(me: Any) -> str:
    parts = [getattr(me, "first_name", None) or "", getattr(me, "last_name", None) or ""]
    full = " ".join(p for p in parts if p).strip()
    return full or getattr(me, "username", None) or f"User {getattr(me, 'id', '')}"


async def _qr_worker(sess: _QrSession) -> None:
    from telethon.errors import SessionPasswordNeededError

    try:
        await sess.client.connect()
        qr = await sess.client.qr_login()
        sess.qr_url = qr.url
        deadline = time.time() + 180
        while time.time() < deadline:
            try:
                await qr.wait(timeout=25)
                break
            except asyncio.TimeoutError:
                if time.time() >= deadline:
                    sess.status = "expired"
                    return
                await qr.recreate()
                sess.qr_url = qr.url
        me = await sess.client.get_me()
        sess.session_str = sess.client.session.save()
        sess.user_id = int(me.id)
        sess.username = getattr(me, "username", None)
        sess.display_name = _display_name(me)
        sess.status = "connected"
    except SessionPasswordNeededError:
        sess.status = "password_required"
        sess.password_event = asyncio.Event()
        try:
            await asyncio.wait_for(sess.password_event.wait(), timeout=180)
            if not sess.password_value:
                sess.status = "error"
                sess.error = "Chưa nhập mật khẩu 2FA."
                return
            await sess.client.sign_in(password=sess.password_value)
            me = await sess.client.get_me()
            sess.session_str = sess.client.session.save()
            sess.user_id = int(me.id)
            sess.username = getattr(me, "username", None)
            sess.display_name = _display_name(me)
            sess.status = "connected"
        except asyncio.TimeoutError:
            sess.status = "expired"
        except Exception as exc:  # noqa: BLE001
            sess.status = "error"
            sess.error = f"Xác thực 2FA thất bại: {type(exc).__name__}"
    except Exception as exc:  # noqa: BLE001
        sess.status = "error"
        sess.error = f"{type(exc).__name__}: {str(exc)[:180]}"
    finally:
        try:
            await sess.client.disconnect()
        except Exception:
            pass


# --- Admin config & QR API --------------------------------------------------


def _ensure_row(conn: psycopg.Connection, workspace_id: UUID) -> dict[str, Any]:
    row = conn.execute(
        "SELECT * FROM workspace_storage_config WHERE workspace_id = %s", (workspace_id,)
    ).fetchone()
    if row is None:
        row = conn.execute(
            "INSERT INTO workspace_storage_config (workspace_id) VALUES (%s) RETURNING *",
            (workspace_id,),
        ).fetchone()
    return row


def get_config(conn: psycopg.Connection, ctx: Ctx) -> dict[str, Any]:
    rbac.require_admin(ctx)
    row = _ensure_row(conn, ctx.workspace_id)
    stats = conn.execute(
        "SELECT count(*)::int AS objects, coalesce(sum(size), 0)::bigint AS total_bytes "
        "FROM telegram_object WHERE workspace_id = %s",
        (ctx.workspace_id,),
    ).fetchone()
    return {
        "backend": row["backend"],
        "connected": bool(row["telegram_session_secret_id"]),
        "has_api_credentials": bool(row["telegram_api_id"] and row["telegram_api_hash_secret_id"]),
        "telegram_api_id": row["telegram_api_id"],
        "telegram_user_id": row["telegram_user_id"],
        "telegram_username": row["telegram_username"],
        "telegram_display_name": row["telegram_display_name"],
        "telegram_chat_id": row["telegram_chat_id"],
        "keep_versions": row["keep_versions"],
        "connected_at": row["connected_at"],
        "objects": stats["objects"] if stats else 0,
        "total_bytes": stats["total_bytes"] if stats else 0,
    }


def update_config(
    conn: psycopg.Connection,
    ctx: Ctx,
    *,
    backend: str | None = None,
    keep_versions: int | None = None,
    chat_id: str | None = None,
) -> dict[str, Any]:
    rbac.require_admin(ctx)
    row = _ensure_row(conn, ctx.workspace_id)
    sets: list[str] = ["updated_at = now()"]
    params: dict[str, Any] = {"ws": ctx.workspace_id}

    if backend is not None:
        if backend not in ("s3", "telegram"):
            raise ServiceError("bad_storage_backend", "Backend lưu trữ phải là s3 hoặc telegram.")
        if backend == "telegram" and not row["telegram_session_secret_id"]:
            raise ServiceError("telegram_not_connected", "Cần kết nối Telegram trước khi bật lưu trữ Telegram.")
        sets.append("backend = %(backend)s")
        params["backend"] = backend

    if keep_versions is not None:
        if not 1 <= int(keep_versions) <= 50:
            raise ServiceError("bad_keep_versions", "Số phiên bản giữ lại phải từ 1 đến 50.")
        sets.append("keep_versions = %(keep_versions)s")
        params["keep_versions"] = int(keep_versions)

    if chat_id is not None:
        cid = chat_id.strip() or "me"
        if len(cid) > 100:
            raise ServiceError("bad_chat_id", "Chat ID tối đa 100 ký tự.")
        sets.append("telegram_chat_id = %(chat_id)s")
        params["chat_id"] = cid

    conn.execute(f"UPDATE workspace_storage_config SET {', '.join(sets)} WHERE workspace_id = %(ws)s", params)
    audit(
        conn,
        ctx,
        "storage.config_update",
        target_kind="workspace",
        target_id=ctx.workspace_id,
        details={k: v for k, v in params.items() if k != "ws"},
    )
    return get_config(conn, ctx)


def start_qr_login(
    conn: psycopg.Connection, ctx: Ctx, api_id: int | None, api_hash: str | None
) -> dict[str, Any]:
    from telethon import TelegramClient
    from telethon.sessions import StringSession

    rbac.require_admin(ctx)
    _cleanup_old_qr()
    row = _ensure_row(conn, ctx.workspace_id)
    eff_api_id = api_id or row["telegram_api_id"]
    if not eff_api_id or int(eff_api_id) <= 0:
        raise ServiceError("bad_telegram_api", "Cần nhập Telegram API ID (lấy tại my.telegram.org).")

    eff_api_hash = (api_hash or "").strip()
    if not eff_api_hash and row["telegram_api_hash_secret_id"]:
        eff_api_hash = read_secret(conn, row["telegram_api_hash_secret_id"], "telegram_api_hash")
    if len(eff_api_hash) < 16:
        raise ServiceError("bad_telegram_api", "Cần nhập Telegram API Hash hợp lệ.")

    hash_secret_id = store_secret(conn, ctx.workspace_id, "telegram_api_hash", eff_api_hash)
    old_hash_id = row["telegram_api_hash_secret_id"]
    conn.execute(
        "UPDATE workspace_storage_config SET telegram_api_id = %s, telegram_api_hash_secret_id = %s, updated_at = now() "
        "WHERE workspace_id = %s",
        (int(eff_api_id), hash_secret_id, ctx.workspace_id),
    )
    if old_hash_id:
        delete_secret(conn, old_hash_id)

    login_id = uuid4().hex
    client = TelegramClient(StringSession(), int(eff_api_id), eff_api_hash, loop=_TG_LOOP._ensure())
    sess = _QrSession(
        login_id=login_id,
        workspace_id=ctx.workspace_id,
        operator_id=ctx.operator_id,
        api_id=int(eff_api_id),
        api_hash=eff_api_hash,
        client=client,
        created_at=time.time(),
    )
    with _QR_LOCK:
        _QR_SESSIONS[login_id] = sess
    _TG_LOOP.submit(_qr_worker(sess))

    deadline = time.time() + 10
    while time.time() < deadline and not sess.qr_url and sess.status == "waiting_scan":
        time.sleep(0.1)

    if sess.status == "error":
        raise ServiceError("telegram_qr_failed", sess.error or "Không tạo được mã QR Telegram.")

    audit(conn, ctx, "storage.telegram_qr_start", target_kind="workspace", target_id=ctx.workspace_id)
    return {"login_id": login_id, "status": sess.status, "qr_url": sess.qr_url}


def poll_qr_login(conn: psycopg.Connection, ctx: Ctx, login_id: str) -> dict[str, Any]:
    rbac.require_admin(ctx)
    with _QR_LOCK:
        sess = _QR_SESSIONS.get(login_id)
    if sess is None or sess.workspace_id != ctx.workspace_id:
        raise ServiceError("qr_not_found", "Phiên quét mã QR đã hết hạn hoặc không tồn tại.", status=404)

    if sess.status == "connected" and not sess.persisted and sess.session_str:
        row = _ensure_row(conn, ctx.workspace_id)
        old_sess_id = row["telegram_session_secret_id"]
        sess_secret_id = store_secret(conn, ctx.workspace_id, "telegram_session", sess.session_str)
        conn.execute(
            """UPDATE workspace_storage_config
               SET telegram_session_secret_id = %s,
                   telegram_user_id = %s,
                   telegram_username = %s,
                   telegram_display_name = %s,
                   backend = 'telegram',
                   connected_at = now(),
                   updated_at = now()
               WHERE workspace_id = %s""",
            (sess_secret_id, sess.user_id, sess.username, sess.display_name, ctx.workspace_id),
        )
        if old_sess_id:
            delete_secret(conn, old_sess_id)
        sess.persisted = True
        sess.session_str = None
        audit(
            conn,
            ctx,
            "storage.telegram_connected",
            target_kind="workspace",
            target_id=ctx.workspace_id,
            details={"telegram_user_id": sess.user_id, "telegram_username": sess.username},
        )

    return {
        "login_id": sess.login_id,
        "status": sess.status,
        "qr_url": sess.qr_url if sess.status == "waiting_scan" else None,
        "error": sess.error,
        "user": (
            {"id": sess.user_id, "username": sess.username, "display_name": sess.display_name}
            if sess.status == "connected"
            else None
        ),
    }


def submit_qr_password(conn: psycopg.Connection, ctx: Ctx, login_id: str, password: str) -> dict[str, Any]:
    rbac.require_admin(ctx)
    with _QR_LOCK:
        sess = _QR_SESSIONS.get(login_id)
    if sess is None or sess.workspace_id != ctx.workspace_id:
        raise ServiceError("qr_not_found", "Phiên quét mã QR không tồn tại.", status=404)
    if sess.status != "password_required" or sess.password_event is None:
        raise ServiceError("bad_qr_state", "Phiên hiện không chờ mật khẩu 2FA.")
    sess.password_value = password
    _TG_LOOP._ensure().call_soon_threadsafe(sess.password_event.set)
    time.sleep(0.8)
    return poll_qr_login(conn, ctx, login_id)


def _client_creds(conn: psycopg.Connection, workspace_id: UUID) -> tuple[int, str, str, str, int]:
    row = conn.execute(
        "SELECT * FROM workspace_storage_config WHERE workspace_id = %s", (workspace_id,)
    ).fetchone()
    if row is None or not (
        row["telegram_api_id"] and row["telegram_api_hash_secret_id"] and row["telegram_session_secret_id"]
    ):
        raise StoreError("Telegram storage is not connected for this workspace")
    api_hash = read_secret(conn, row["telegram_api_hash_secret_id"], "telegram_api_hash")
    session_str = read_secret(conn, row["telegram_session_secret_id"], "telegram_session")
    return (
        int(row["telegram_api_id"]),
        api_hash,
        session_str,
        row["telegram_chat_id"] or "me",
        int(row["keep_versions"] or 3),
    )


def test_connection(conn: psycopg.Connection, ctx: Ctx) -> dict[str, Any]:
    from telethon import TelegramClient
    from telethon.sessions import StringSession

    rbac.require_admin(ctx)
    api_id, api_hash, session_str, _chat_id, _keep = _client_creds(conn, ctx.workspace_id)

    async def _ping() -> dict[str, Any]:
        client = TelegramClient(StringSession(session_str), api_id, api_hash, loop=_TG_LOOP._ensure())
        await client.connect()
        try:
            me = await client.get_me()
            if me is None:
                raise StoreError("Telegram session is no longer authorized")
            return {"ok": True, "user_id": int(me.id), "username": getattr(me, "username", None), "display_name": _display_name(me)}
        finally:
            await client.disconnect()

    try:
        return _TG_LOOP.run(_ping(), timeout=20)
    except Exception as exc:  # noqa: BLE001
        raise ServiceError("telegram_test_failed", f"Kiểm tra Telegram thất bại: {type(exc).__name__}") from exc


def disconnect(conn: psycopg.Connection, ctx: Ctx) -> dict[str, Any]:
    rbac.require_admin(ctx)
    row = _ensure_row(conn, ctx.workspace_id)
    old_sess_id = row["telegram_session_secret_id"]
    conn.execute(
        """UPDATE workspace_storage_config
           SET backend = 's3',
               telegram_session_secret_id = NULL,
               telegram_user_id = NULL,
               telegram_username = NULL,
               telegram_display_name = NULL,
               connected_at = NULL,
               updated_at = now()
           WHERE workspace_id = %s""",
        (ctx.workspace_id,),
    )
    if old_sess_id:
        delete_secret(conn, old_sess_id)
    audit(conn, ctx, "storage.telegram_disconnected", target_kind="workspace", target_id=ctx.workspace_id)
    return get_config(conn, ctx)


# --- TelegramBackend + HybridObjectStore ------------------------------------


class TelegramBackend:
    """Uploads/downloads chunked encrypted snapshots to/from Telegram."""

    def __init__(self, database_url: str, master_key: bytes, *, chunk_size: int = DEFAULT_CHUNK_SIZE) -> None:
        self.database_url = database_url
        self.master_key = master_key
        self.chunk_size = chunk_size

    @contextlib.contextmanager
    def _with_conn(self) -> Any:
        from .. import db

        if db._pool is not None:
            with db._pool.connection() as conn:
                yield conn
            return
        with psycopg.connect(self.database_url, row_factory=dict_row) as conn:
            yield conn

    def has_object(self, key: str) -> bool:
        with self._with_conn() as c:
            return c.execute("SELECT 1 FROM telegram_object WHERE object_key = %s", (key,)).fetchone() is not None

    def workspace_backend(self, workspace_id: UUID) -> str:
        with self._with_conn() as c:
            row = c.execute(
                "SELECT backend, telegram_session_secret_id FROM workspace_storage_config WHERE workspace_id = %s",
                (workspace_id,),
            ).fetchone()
            if row and row["backend"] == "telegram" and row["telegram_session_secret_id"]:
                return "telegram"
            return "s3"

    def upload(self, key: str, data: bytes) -> str:
        from telethon.errors import FloodWaitError

        digest = hashlib.sha256(data).hexdigest()
        ws_id, profile_id, snapshot_id = parse_key_ids(key)
        if ws_id is None:
            raise StoreError(f"invalid object key for Telegram store: {key!r}")

        with self._with_conn() as c:
            existing = c.execute(
                "SELECT sha256 FROM telegram_object WHERE object_key = %s", (key,)
            ).fetchone()
            if existing is not None:
                if existing["sha256"] != digest:
                    raise StoreError(f"object {key} exists with different content")
                return digest
            from .common import set_master_key

            set_master_key(self.master_key)
            api_id, api_hash, session_str, chat_id, keep_versions = _client_creds(c, ws_id)

        chunks = split_chunks(data, self.chunk_size)
        base_name = key.rsplit("/", 1)[-1]

        async def _send_all() -> list[int]:
            async with _TG_LOOP.transfer_sem():
                last_exc: Exception | None = None
                for attempt in range(3):
                    client_key, client = await _TG_LOOP.get_client(api_id, api_hash, session_str)
                    msg_ids: list[int] = []
                    try:
                        total = len(chunks)
                        for idx, chunk in enumerate(chunks, 1):
                            buf = io.BytesIO(chunk)
                            buf.name = base_name if total == 1 else f"{base_name}.part{idx:03d}"
                            caption = f"profilehub|{snapshot_id or base_name}|{idx}/{total}"
                            sent = await client.send_file(chat_id, buf, force_document=True, caption=caption)
                            msg_ids.append(int(sent.id))
                        return msg_ids
                    except FloodWaitError as exc:
                        last_exc = exc
                        if msg_ids:
                            with contextlib.suppress(Exception):
                                await client.delete_messages(chat_id, msg_ids)
                        if attempt >= 2:
                            raise
                        await asyncio.sleep(min(int(exc.seconds) + 1, 60))
                    except (OSError, ConnectionError, asyncio.TimeoutError) as exc:
                        last_exc = exc
                        if msg_ids:
                            with contextlib.suppress(Exception):
                                await client.delete_messages(chat_id, msg_ids)
                        await _TG_LOOP.reset_client(client_key)
                        if attempt >= 2:
                            raise
                        await asyncio.sleep(0.5)
                    except Exception:
                        if msg_ids:
                            with contextlib.suppress(Exception):
                                await client.delete_messages(chat_id, msg_ids)
                        raise
                assert last_exc is not None
                raise last_exc

        msg_ids = _TG_LOOP.run(_send_all(), timeout=600)

        with self._with_conn() as c:
            with c.transaction():
                c.execute(
                    """INSERT INTO telegram_object
                       (object_key, workspace_id, profile_id, snapshot_id, chat_id, message_ids, chunk_size, size, sha256)
                       VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                       ON CONFLICT (object_key) DO NOTHING""",
                    (key, ws_id, profile_id, snapshot_id, chat_id, msg_ids, self.chunk_size, len(data), digest),
                )
        if profile_id is not None:
            self.prune_old_versions(ws_id, profile_id, keep_versions)
        return digest

    def download(self, key: str) -> bytes:
        from telethon.errors import FloodWaitError

        with self._with_conn() as c:
            obj = c.execute("SELECT * FROM telegram_object WHERE object_key = %s", (key,)).fetchone()
            if obj is None:
                raise StoreError(f"object {key} not found in Telegram store")
            from .common import set_master_key

            set_master_key(self.master_key)
            api_id, api_hash, session_str, _chat_id, _keep = _client_creds(c, obj["workspace_id"])
            chat_id = obj["chat_id"]
            msg_ids = list(obj["message_ids"])
            expected_sha = obj["sha256"]

        async def _fetch_all() -> bytes:
            async with _TG_LOOP.transfer_sem():
                last_exc: Exception | None = None
                for attempt in range(3):
                    client_key, client = await _TG_LOOP.get_client(api_id, api_hash, session_str)
                    try:
                        msgs = await client.get_messages(chat_id, ids=msg_ids)
                        if not isinstance(msgs, list):
                            msgs = [msgs]
                        out = bytearray()
                        for m in msgs:
                            if m is None:
                                raise StoreError("Telegram message was deleted")
                            buf = io.BytesIO()
                            await client.download_media(m, file=buf)
                            out.extend(buf.getvalue())
                        return bytes(out)
                    except FloodWaitError as exc:
                        last_exc = exc
                        if attempt >= 2:
                            raise
                        await asyncio.sleep(min(int(exc.seconds) + 1, 60))
                    except (OSError, ConnectionError, asyncio.TimeoutError) as exc:
                        last_exc = exc
                        await _TG_LOOP.reset_client(client_key)
                        if attempt >= 2:
                            raise
                        await asyncio.sleep(0.5)
                assert last_exc is not None
                raise last_exc

        data = _TG_LOOP.run(_fetch_all(), timeout=600)
        if hashlib.sha256(data).hexdigest() != expected_sha:
            raise StoreError(f"Telegram checksum mismatch for {key}")
        return data

    def prune_old_versions(self, workspace_id: UUID, profile_id: UUID, keep_versions: int) -> int:
        """Delete Telegram messages for snapshots older than `keep_versions`, keeping head & pending."""
        from telethon.errors import FloodWaitError

        with self._with_conn() as c:
            protected_rows = c.execute(
                """SELECT ss.object_key
                   FROM browser_profile bp
                   JOIN session_revision sr ON sr.profile_id = bp.id AND sr.rev = bp.head_session_rev
                   JOIN session_snapshot ss ON ss.snapshot_id = sr.snapshot_id
                   WHERE bp.id = %s AND ss.object_key IS NOT NULL
                   UNION
                   SELECT oa.object_key
                   FROM operation_artifact oa
                   JOIN checkpoint_operation co ON co.operation_id = oa.operation_id
                   WHERE co.profile_id = %s AND co.state = 'pending' AND oa.object_key IS NOT NULL""",
                (profile_id, profile_id),
            ).fetchall()
            protected = {r["object_key"] for r in protected_rows}
            rows = c.execute(
                "SELECT object_key, chat_id, message_ids FROM telegram_object "
                "WHERE profile_id = %s ORDER BY created_at DESC",
                (profile_id,),
            ).fetchall()
            if len(rows) <= keep_versions:
                return 0
            to_delete = [r for r in rows[keep_versions:] if r["object_key"] not in protected]
            if not to_delete:
                return 0
            from .common import set_master_key

            set_master_key(self.master_key)
            api_id, api_hash, session_str, _chat_id, _keep = _client_creds(c, workspace_id)

        by_chat: dict[str, list[int]] = {}
        keys: list[str] = []
        for r in to_delete:
            keys.append(r["object_key"])
            by_chat.setdefault(r["chat_id"], []).extend(int(mid) for mid in r["message_ids"])

        async def _del() -> None:
            async with _TG_LOOP.transfer_sem():
                for attempt in range(3):
                    client_key, client = await _TG_LOOP.get_client(api_id, api_hash, session_str)
                    try:
                        for cid, mids in by_chat.items():
                            await client.delete_messages(cid, mids)
                        return
                    except FloodWaitError as exc:
                        if attempt >= 2:
                            raise
                        await asyncio.sleep(min(int(exc.seconds) + 1, 60))
                    except (OSError, ConnectionError, asyncio.TimeoutError):
                        await _TG_LOOP.reset_client(client_key)
                        if attempt >= 2:
                            raise
                        await asyncio.sleep(0.5)

        try:
            _TG_LOOP.run(_del(), timeout=60)
        except Exception:
            return 0

        with self._with_conn() as c:
            with c.transaction():
                c.execute("DELETE FROM telegram_object WHERE object_key = ANY(%s)", (keys,))
        return len(keys)


class HybridObjectStore:
    """Routes reads/writes between S3/Local fallback and Telegram Cloud Storage."""

    def __init__(self, fallback: Any, database_url: str, master_key: bytes) -> None:
        self.fallback = fallback
        self.tg = TelegramBackend(database_url, master_key)
        self.master_key = master_key

    def exists(self, key: str) -> bool:
        if self.tg.has_object(key):
            return True
        return self.fallback.exists(key)

    def get(self, key: str) -> bytes:
        if self.tg.has_object(key):
            return self.tg.download(key)
        return self.fallback.get(key)

    def put_verified(self, key: str, data: bytes) -> str:
        ws_id, _pid, _sid = parse_key_ids(key)
        if ws_id is not None and self.tg.workspace_backend(ws_id) == "telegram":
            return self.tg.upload(key, data)
        return self.fallback.put_verified(key, data)

    def presign(self, method: str, key: str, expires_s: int = 900, *, base_url: str | None = None) -> dict[str, Any]:
        ws_id, _pid, _sid = parse_key_ids(key)
        use_tg = self.tg.has_object(key) or (
            ws_id is not None and self.tg.workspace_backend(ws_id) == "telegram"
        )
        if not use_tg and not isinstance(self.fallback, LocalObjectStore):
            return self.fallback.presign(method, key, expires_s)
        if not base_url:
            raise StoreError("base_url required for blob proxy presign")
        exp = int(time.time()) + int(expires_s)
        sig = sign_blob_params(self.master_key, method, key, exp)
        url = f"{base_url.rstrip('/')}/worker/v1/objects/blob?key={quote(key, safe='')}&m={method}&exp={exp}&sig={sig}"
        headers = {"Content-Type": "application/octet-stream"} if method == "put" else {}
        return {"url": url, "headers": headers}
