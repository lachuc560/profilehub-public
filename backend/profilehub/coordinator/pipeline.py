"""Agent-side snapshot pipeline (CLOUD_SYNC_DESIGN §5.4).

resolve -> seal once -> durable quarantine -> register (quarantined, binds the
operation's one snapshot) -> verify local copy -> upload + verify ->
register (uploaded) -> commit -> drop quarantine. Each arrow is a separate
call/transaction, as it would be across the network, so a crash or a lost
ACK can happen between any two of them. `faults` lets tests inject one.

The coordinator is a client (coordinator/client.py): DbCoordinator in DEV,
HttpCoordinator over the worker channel (ADR-005). Sealing uses the master key
only where it lives (coordinator, DEV); a worker passes no master key and
seals under the data key the coordinator issues for the operation.
"""

from __future__ import annotations

import hashlib
from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager
from typing import Any
from uuid import UUID

import psycopg

from . import core
from .client import as_client
from .store import ObjectStore, Quarantine, StoreError, object_key, seal_snapshot, seal_with_artifact

Tx = Callable[[], AbstractContextManager[psycopg.Connection]]


class Fault(Exception):
    """An injected failure (crash, network loss) at a named point."""


def _maybe(faults: set[str], point: str) -> None:
    if point in faults:
        faults.discard(point)
        raise Fault(point)


def export_and_commit(
    tx: Any,
    store: ObjectStore,
    quarantine: Quarantine,
    *,
    master_key: bytes | None,
    workspace_id: UUID,
    profile_id: UUID,
    operation_id: UUID,
    plaintext: bytes,
    fmt: str,
    engine: str,
    engine_build_id: str,
    identity_version: int,
    receipt: dict[str, Any] | None = None,
    base_full_rev: int | None = None,
    faults: set[str] | None = None,
) -> core.CommitResult:
    """Resolve first, then seal at most once per operation. A retry of the
    whole entrypoint (lost ACK, agent restart) reuses the quarantined artifact
    and lands on the same revision; different content for the same operation
    is refused."""
    faults = faults if faults is not None else set()
    coord = as_client(tx)
    plain_sha = hashlib.sha256(plaintext).hexdigest()
    with quarantine.operation_lock(operation_id):
        op = res = coord.resolve_operation(operation_id)
        local = quarantine.get(operation_id)
        if res["state"] == "committed":
            if local is not None:
                quarantine.remove(local)
            return core.CommitResult(res["rev"], True)
        if res["state"] == "orphaned":
            raise core.CoordinatorError("base_mismatch", "head moved on; snapshot kept as an orphan")
        if res["state"] != "pending":
            raise core.CoordinatorError("operation_finished", f"operation is {res['state']}")
        if local is not None:
            if local.get("plaintext_sha256") != plain_sha:
                raise core.CoordinatorError("artifact_conflict", "this operation already sealed different content")
            manifest = local
        elif res["snapshot_id"] is not None:
            if res["snapshot_status"] == "uploaded":
                return finish_from_store(coord, store, operation_id, workspace_id=workspace_id, faults=faults)
            raise core.CoordinatorError("artifact_missing", f"operation is bound to snapshot {res['snapshot_id']} "
                                        "but no local copy exists; recovery decides")
        else:
            if master_key is not None:
                sealed = seal_snapshot(master_key, 1, workspace_id, profile_id, identity_version, plaintext)
            else:
                artifact = coord.issue_artifact(operation_id)
                if artifact["envelope"]["identity_version"] != identity_version:
                    raise core.CoordinatorError("identity_mismatch", "the profile's identity version changed")
                sealed = seal_with_artifact(artifact, workspace_id, profile_id, plaintext)
            manifest = {
                "operation_id": str(operation_id), "snapshot_id": str(sealed.snapshot_id), "profile_id": str(profile_id),
                "runtime_id": str(op["runtime_id"]) if op["runtime_id"] else None, "kind": op["kind"],
                "expected_base_rev": op["expected_base_rev"], "fencing_token": op["fencing_token"],
                "ciphertext_sha256": sealed.sha256, "size": len(sealed.ciphertext), "envelope": sealed.envelope,
                "format": fmt, "engine": engine, "engine_build_id": engine_build_id, "receipt": receipt,
                "base_full_rev": base_full_rev, "plaintext_sha256": plain_sha,
                "workspace_id": str(workspace_id),  # lets a restarted worker finish it (quarantine sweep)
            }
            quarantine.put(manifest, sealed.ciphertext)
        _maybe(faults, "after_quarantine")
        _register(coord, manifest, status="quarantined", key=None)
        return finish(coord, store, quarantine, manifest, workspace_id=workspace_id, faults=faults)


def _register(coord: Any, manifest: dict[str, Any], *, status: str, key: str | None) -> dict:
    return coord.register_snapshot(
        UUID(manifest["operation_id"]), UUID(manifest["snapshot_id"]), fmt=manifest["format"],
        engine=manifest["engine"], engine_build_id=manifest["engine_build_id"], object_key=key,
        ciphertext_sha256=manifest["ciphertext_sha256"], size=manifest["size"], envelope=manifest["envelope"],
        status=status, receipt=manifest.get("receipt"), base_full_rev=manifest.get("base_full_rev"))


def finish(tx: Any, store: ObjectStore, quarantine: Quarantine, manifest: dict[str, Any], *,
           workspace_id: UUID, commit_operation_id: UUID | None = None,
           faults: set[str] | None = None) -> core.CommitResult:
    """Upload a quarantined snapshot and commit it. Re-runnable after any crash:
    the local copy is checked against its immutable manifest before upload, the
    verified upload digest against the manifest before register/commit, and the
    manifest against the snapshot the coordinator bound. Any mismatch stops
    here: no revision, no Ready, the damaged copy kept for diagnosis."""
    faults = faults if faults is not None else set()
    coord = as_client(tx)
    op_id, sid = UUID(manifest["operation_id"]), UUID(manifest["snapshot_id"])
    data = quarantine.read(manifest)  # QuarantineCorrupt if size/sha256 changed since sealing
    bound = coord.bound_snapshot(op_id)
    if bound is not None:
        if bound["snapshot_id"] != sid:
            raise core.CoordinatorError("snapshot_conflict", f"operation is bound to snapshot {bound['snapshot_id']}")
        diff = [k for k in core.SNAPSHOT_FIELDS if bound[k] != manifest.get(k)]
        if diff:
            raise core.CoordinatorError("snapshot_mismatch", f"manifest differs from the bound snapshot: {', '.join(diff)}")
    key = object_key(workspace_id, UUID(manifest["profile_id"]), sid)
    _maybe(faults, "before_upload")
    digest = store.put_verified(key, data)
    if digest != manifest["ciphertext_sha256"]:
        raise StoreError("uploaded digest differs from the manifest")
    _maybe(faults, "after_upload")
    _register(coord, manifest, status="uploaded", key=key)
    _maybe(faults, "before_commit")
    # A fault raised inside the commit call rolls it back (DbCoordinator; tests).
    result = coord.commit(commit_operation_id or op_id, inside=lambda: _maybe(faults, "commit_ack_lost"))
    _maybe(faults, "after_commit_before_ack")  # committed, but the agent never hears it
    if result.orphaned:
        # Keep the quarantined copy: an admin decides what to do with the orphan.
        raise core.CoordinatorError("base_mismatch", "head moved on; snapshot kept as an orphan")
    quarantine.remove(manifest)
    return result


def finish_from_store(tx: Any, store: ObjectStore, operation_id: UUID, *, workspace_id: UUID,
                      commit_operation_id: UUID | None = None, faults: set[str] | None = None) -> core.CommitResult:
    """The local copy is gone but the bound snapshot was uploaded: verify the
    object against the bound digest, then commit."""
    faults = faults if faults is not None else set()
    coord = as_client(tx)
    bound = coord.bound_snapshot(operation_id)
    if bound is None or bound["status"] != "uploaded" or not bound["object_key"]:
        raise core.CoordinatorError("artifact_missing", "no uploaded snapshot to commit")
    if hashlib.sha256(store.get(bound["object_key"])).hexdigest() != bound["ciphertext_sha256"]:
        raise StoreError("stored object differs from the bound snapshot")
    _maybe(faults, "before_commit")
    result = coord.commit(commit_operation_id or operation_id)
    if result.orphaned:
        raise core.CoordinatorError("base_mismatch", "head moved on; snapshot kept as an orphan")
    return result


def iter_pending(quarantine: Quarantine) -> Iterator[dict[str, Any]]:
    yield from quarantine.list()
