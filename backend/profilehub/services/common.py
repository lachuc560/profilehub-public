"""Shared service types: the request context, typed errors, audit and secrets."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any
from uuid import UUID

import psycopg
from psycopg.types.json import Jsonb

from ..security import envelope


@dataclass(frozen=True)
class Ctx:
    """Who is acting. Built from a verified session (or the CLI)."""

    operator_id: UUID | None
    workspace_id: UUID
    role: str  # admin / staff / system
    name: str = ""
    session_id: UUID | None = None
    ip: str | None = None
    actor_kind: str = "operator"

    @property
    def is_admin(self) -> bool:
        return self.role in ("admin", "system")


class ServiceError(Exception):
    """An error the API returns as {"error": {code, message, action}}.

    `message` is Vietnamese UI copy; `action` names what the user can do next.
    """

    status = 400

    def __init__(self, code: str, message: str, action: str | None = None, status: int | None = None, **extra: Any):
        super().__init__(message)
        self.code = code
        self.message = message
        self.action = action
        if status is not None:
            self.status = status
        self.extra = extra


class NotFound(ServiceError):
    status = 404


class Forbidden(ServiceError):
    status = 403


class Conflict(ServiceError):
    status = 409


# --- audit ------------------------------------------------------------------

_SECRET_KEY = re.compile(r"pass(word)?|secret|token|cookie|seed|otp|totp|key|credential", re.I)


def redact(value: Any) -> Any:
    """Drop secret-looking keys from audit details, recursively."""
    if isinstance(value, dict):
        return {
            k: ("[redacted]" if _SECRET_KEY.search(str(k)) else redact(v)) for k, v in value.items()
        }
    if isinstance(value, list):
        return [redact(v) for v in value]
    return value


def audit(
    conn: psycopg.Connection,
    ctx: Ctx,
    action: str,
    *,
    target_kind: str | None = None,
    target_id: UUID | str | None = None,
    profile_id: UUID | str | None = None,
    details: dict[str, Any] | None = None,
    result: str = "ok",
) -> None:
    conn.execute(
        """INSERT INTO audit_event (workspace_id, actor_kind, actor_id, client_session_id, action, result,
                                    target_kind, target_id, profile_id, details, ip)
           VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)""",
        (
            ctx.workspace_id,
            ctx.actor_kind,
            ctx.operator_id,
            ctx.session_id,
            action,
            result,
            target_kind,
            target_id,
            profile_id,
            Jsonb(redact(details or {})),
            ctx.ip,
        ),
    )


def audit_detached(ctx: Ctx, action: str, **kwargs: Any) -> None:
    """Record an audit event in its own transaction.

    For refusals: the request's transaction rolls back with the error, and the
    attempt must still be on record.
    """
    from .. import db

    with db.tx() as c:
        audit(c, ctx, action, **kwargs)


# --- secrets ----------------------------------------------------------------

_master_key: bytes | None = None
KEY_VERSION = 1


def set_master_key(key: bytes) -> None:
    global _master_key
    if len(key) != 32:
        raise ValueError("master key must be 32 bytes")
    _master_key = key


def _key() -> bytes:
    if _master_key is None:
        raise RuntimeError("master key is not loaded")
    return _master_key


def ensure_key_version(conn: psycopg.Connection) -> None:
    conn.execute(
        "INSERT INTO key_version (version, status) VALUES (%s, 'active') ON CONFLICT DO NOTHING",
        (KEY_VERSION,),
    )


def store_secret(conn: psycopg.Connection, workspace_id: UUID, kind: str, plaintext: str) -> UUID:
    ensure_key_version(conn)
    secret_id = conn.execute("SELECT gen_random_uuid() AS id").fetchone()["id"]
    env = envelope.seal(
        _key(), KEY_VERSION, plaintext.encode("utf-8"), envelope.secret_aad(str(workspace_id), str(secret_id), kind)
    )
    conn.execute(
        """INSERT INTO secret (id, workspace_id, kind, envelope_version, wrapping_key_version,
                               wrapped_dek, dek_nonce, nonce, ciphertext)
           VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)""",
        (secret_id, workspace_id, kind, env.version, env.key_version, env.wrapped_dek, env.dek_nonce, env.nonce, env.ciphertext),
    )
    return secret_id


def read_secret(conn: psycopg.Connection, secret_id: UUID, kind: str, master_key: bytes | None = None) -> str:
    """`master_key` for callers that hold it explicitly (the worker API process);
    otherwise the process-wide key set at startup."""
    row = conn.execute("SELECT * FROM secret WHERE id = %s AND kind = %s", (secret_id, kind)).fetchone()
    if row is None:
        raise NotFound("secret_not_found", "Không tìm thấy dữ liệu bí mật.")
    env = envelope.Envelope(
        row["envelope_version"],
        row["wrapping_key_version"],
        bytes(row["wrapped_dek"]),
        bytes(row["dek_nonce"]),
        bytes(row["nonce"]),
        bytes(row["ciphertext"]),
    )
    aad = envelope.secret_aad(str(row["workspace_id"]), str(row["id"]), row["kind"])
    return envelope.open_(master_key or _key(), env, aad).decode("utf-8")


def delete_secret(conn: psycopg.Connection, secret_id: UUID) -> None:
    conn.execute("DELETE FROM secret WHERE id = %s", (secret_id,))
