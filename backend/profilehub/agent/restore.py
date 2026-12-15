"""Staged, verified restore of a profile's head (ADR-003 v2; REVIEW_V5 §4).

The checks live here, in the product path, so a worker never calls a bare
unpack: head -> (full [+ overlay]) by lineage; every snapshot of this profile,
engine, build and CURRENT identity version; the downloaded bytes against the
committed size and SHA-256; the envelope opened with its AAD; the inner
manifest's build, receipt and identity against the committed ones; the
archive extracted into a fresh, empty volume that is discarded on any
failure. The caller supplies the I/O (object store, volume, unpack in the
runtime image) as callables.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any
from uuid import UUID

import psycopg

from ..coordinator.core import INITIAL_FORMAT, OVERLAY_FORMAT
from ..coordinator.store import open_snapshot, open_with_dek


class RestoreRefused(RuntimeError):
    pass


@dataclass
class RestorePlan:
    profile_id: UUID
    head_rev: int
    full_rev: int
    full: dict[str, Any]
    overlay: dict[str, Any] | None
    engine: str
    build: str
    full_format: str
    identity_version: int | None
    identity_checksum: str | None


def _snapshot(conn: psycopg.Connection, profile_id: UUID, rev: int) -> dict[str, Any]:
    row = conn.execute("""SELECT s.* FROM session_revision r JOIN session_snapshot s ON s.snapshot_id = r.snapshot_id
                          WHERE r.profile_id = %s AND r.rev = %s""", (profile_id, rev)).fetchone()
    if row is None:
        raise RestoreRefused(f"r{rev} has no committed snapshot")
    return row


def plan_restore(conn: psycopg.Connection, profile_id: UUID) -> RestorePlan:
    profile = conn.execute("""SELECT p.engine, p.engine_build_id, p.head_session_rev, p.current_identity_version,
                                     b.snapshot_format FROM browser_profile p JOIN engine_build b ON b.id = p.engine_build_id
                              WHERE p.id = %s""", (profile_id,)).fetchone()
    if profile is None or profile["head_session_rev"] is None:
        raise RestoreRefused("profile has no committed head")
    identity = conn.execute("SELECT version, checksum FROM identity_version WHERE profile_id = %s AND is_current",
                            (profile_id,)).fetchone()
    head = _snapshot(conn, profile_id, profile["head_session_rev"])
    if head["format"] == OVERLAY_FORMAT:
        if head["base_full_rev"] is None:
            raise RestoreRefused("overlay without a base")
        full, overlay, full_rev = _snapshot(conn, profile_id, head["base_full_rev"]), head, head["base_full_rev"]
        if full["format"] not in (profile["snapshot_format"], INITIAL_FORMAT) or full["base_full_rev"] is not None:
            raise RestoreRefused(f"base r{full_rev} is {full['format']}, not a full or r0 of this build")
    elif head["format"] in (profile["snapshot_format"], INITIAL_FORMAT):
        full, overlay, full_rev = head, None, profile["head_session_rev"]
    else:
        raise RestoreRefused(f"head r{profile['head_session_rev']} is {head['format']}: not restorable by this build")
    want_version = profile["current_identity_version"]
    for snap in filter(None, (full, overlay)):
        if snap["engine"] != profile["engine"] or snap["engine_build_id"] != profile["engine_build_id"]:
            raise RestoreRefused(f"snapshot is {snap['engine_build_id']}, profile is {profile['engine_build_id']}")
        if want_version is not None and snap["envelope"].get("identity_version") != want_version:
            raise RestoreRefused("snapshot belongs to another identity version")
    return RestorePlan(profile_id, profile["head_session_rev"], full_rev, full, overlay, profile["engine"],
                       profile["engine_build_id"], profile["snapshot_format"], want_version,
                       identity["checksum"] if identity else None)


def open_verified(ciphertext: bytes, snap: dict[str, Any], *, master_key: bytes, workspace_id: UUID,
                  profile_id: UUID, identity_version: int | None) -> bytes:
    """Committed size + SHA-256 first, then the envelope with its AAD (which
    binds workspace, profile, snapshot id and identity version)."""
    if len(ciphertext) != snap["size"] or hashlib.sha256(ciphertext).hexdigest() != snap["ciphertext_sha256"]:
        raise RestoreRefused("downloaded object does not match the committed digest")
    if identity_version is not None and snap["envelope"].get("identity_version") != identity_version:
        raise RestoreRefused("envelope identity version differs from the profile's")
    return open_snapshot(master_key, workspace_id, profile_id, snap["snapshot_id"], snap["envelope"], ciphertext)


def plan_from_material(material: dict[str, Any]) -> RestorePlan:
    """The plan the coordinator computed (worker_ops.restore_material), as it
    arrives over the worker channel. The same fields plan_restore returns."""
    p = material["plan"]

    def snap(row: dict[str, Any] | None) -> dict[str, Any] | None:
        if row is None:
            return None
        return {**row, "snapshot_id": UUID(str(row["snapshot_id"])), "operation_id": UUID(str(row["operation_id"]))}

    return RestorePlan(UUID(str(p["profile_id"])), p["head_rev"], p["full_rev"], snap(p["full"]), snap(p["overlay"]),
                       p["engine"], p["build"], p["full_format"], p["identity_version"], p["identity_checksum"])


def open_with_key(ciphertext: bytes, snap: dict[str, Any], *, dek: bytes, workspace_id: UUID, profile_id: UUID,
                  identity_version: int | None) -> bytes:
    """open_verified for a worker: the data key comes from the coordinator
    (ADR-005), never the master key. Same checks first: committed size and
    SHA-256, then the identity version, then the AAD-bound decryption."""
    if len(ciphertext) != snap["size"] or hashlib.sha256(ciphertext).hexdigest() != snap["ciphertext_sha256"]:
        raise RestoreRefused("downloaded object does not match the committed digest")
    if identity_version is not None and snap["envelope"].get("identity_version") != identity_version:
        raise RestoreRefused("envelope identity version differs from the profile's")
    return open_with_dek(dek, workspace_id, profile_id, snap["snapshot_id"], snap["envelope"], ciphertext)


def staged_restore(plan: RestorePlan, *, fetch: Callable[[dict[str, Any]], bytes],
                   prepare_empty: Callable[[], None], unpack: Callable[[bytes], dict[str, Any]],
                   discard: Callable[[], None], expect_identity: str | None = None) -> dict[str, Any]:
    """Run the restore into a fresh volume. `fetch(snap)` returns the verified
    plaintext (use open_verified); `unpack(tar)` extracts in the runtime image
    and returns its manifest (it verifies content, build and limits itself)."""
    want_identity = expect_identity or plan.identity_checksum
    out: dict[str, Any] = {"head": plan.head_rev, "full_rev": plan.full_rev, "full_format": plan.full["format"],
                           "overlay": plan.overlay is not None}
    prepare_empty()
    try:
        if plan.full["format"] == INITIAL_FORMAT:
            if fetch(plan.full) != b"":
                raise RestoreRefused("r0 is typed empty but carries data")
            out["unpacked"] = "empty profile (r0)"
        else:
            manifest = unpack(fetch(plan.full))
            receipt = manifest.get("clean_close") or {}
            if manifest.get("build") != plan.build:
                raise RestoreRefused("inner manifest build differs from the profile")
            if plan.full.get("receipt") is None:
                got_identity = manifest.get("identity_checksum") or receipt.get("identity_checksum")
                if want_identity is None or got_identity != want_identity:
                    raise RestoreRefused("inner manifest identity differs from the profile")
            else:
                if want_identity is None or receipt.get("identity_checksum") != want_identity:
                    raise RestoreRefused("inner manifest identity differs from the profile")
                if receipt != plan.full["receipt"]:
                    raise RestoreRefused("inner receipt differs from the committed receipt")
            out["unpacked"] = {k: manifest.get(k) for k in ("files", "bytes", "content_sha256")}
        if plan.overlay is not None:
            doc = json.loads(fetch(plan.overlay))
            if doc.get("format") != OVERLAY_FORMAT or not isinstance(doc.get("state"), dict):
                raise RestoreRefused("overlay document format")
            out["overlay_spec"] = doc
            out["overlay_summary"] = {"cookies": len(doc["state"].get("cookies") or []),
                                      "origins": [o["origin"] for o in doc["state"].get("origins") or []]}
    except Exception:
        discard()
        raise
    return out
