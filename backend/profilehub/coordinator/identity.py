"""Identity versions as exact canonical JSON (migration 0009).

An identity is immutable and bound by its checksum (ADR-004): a launch, the
clean-close receipt and restore all compare against it. It is therefore stored
as the exact canonical JSON text and loaded from that text, never rebuilt from
a jsonb round-trip (which turns large floats into integers).
"""

from __future__ import annotations

import json
from typing import Any
from uuid import UUID

import psycopg
from psycopg.types.json import Jsonb

from ..engines.contract import Identity, canonical_json, canonical_sha256
from .core import CoordinatorError

COLUMNS = ("engine", "engine_build_id", "config_schema_version", "target_os", "locale", "timezone", "geolocation",
           "payload")


def store_identity(conn: psycopg.Connection, profile_id: UUID, version: int, identity: dict[str, Any], *,
                   reason: str = "create", created_by: UUID | None = None) -> str:
    """Insert one identity version (current). Returns its checksum."""
    canonical = Identity.from_canonical(identity).canonical()  # validates and normalizes
    checksum = canonical_sha256(canonical)
    conn.execute("UPDATE identity_version SET is_current = false WHERE profile_id = %s AND is_current", (profile_id,))
    conn.execute(
        """INSERT INTO identity_version (profile_id, version, engine, engine_build_id, config_schema_version, target_os,
               locale, timezone, geolocation, payload, checksum, identity_hash, reason, created_by, canonical)
           VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)""",
        (profile_id, version, canonical["engine"], canonical["engine_build_id"], canonical["config_schema_version"],
         canonical["target_os"], canonical["locale"], canonical["timezone"],
         Jsonb(canonical["geolocation"]) if canonical["geolocation"] else None, Jsonb(canonical["payload"]), checksum,
         checksum, reason, created_by, canonical_json(canonical)))
    conn.execute("UPDATE browser_profile SET current_identity_version = %s WHERE id = %s", (version, profile_id))
    return checksum


def load_identity(conn: psycopg.Connection, profile_id: UUID) -> tuple[dict[str, Any], str, int]:
    """(canonical identity, checksum, version) of the current identity, exactly
    as stored. Refused when the stored text or columns do not reproduce the
    stored checksum: a launch never runs a drifted identity."""
    row = conn.execute("SELECT * FROM identity_version WHERE profile_id = %s AND is_current", (profile_id,)).fetchone()
    if row is None:
        raise CoordinatorError("identity_missing", "the profile has no current identity")
    identity = json.loads(row["canonical"]) if row["canonical"] else {k: row[k] for k in COLUMNS}
    if canonical_sha256(identity) != row["checksum"]:
        raise CoordinatorError("identity_corrupt", "the stored identity does not match its checksum")
    return identity, row["checksum"], row["version"]
