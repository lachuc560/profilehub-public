"""Snapshot object store (S3 API: Cloudflare R2 in production, SeaweedFS in DEV)
and the agent-side snapshot pipeline: seal -> quarantine -> upload -> verify ->
register -> commit (CLOUD_SYNC_DESIGN §4.2-§5.4)."""

from __future__ import annotations

import base64
import contextlib
import hashlib
import json
import os
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

from ..security import envelope


class StoreError(RuntimeError):
    pass


class QuarantineCorrupt(StoreError):
    """The local copy no longer matches its immutable manifest."""


def _client_error_code(e: Exception) -> str:
    resp = getattr(e, "response", None) or {}
    return str((resp.get("Error") or {}).get("Code") or resp.get("ResponseMetadata", {}).get("HTTPStatusCode") or "")


class ObjectStore:
    """Write-once objects. Upload is verified by reading the bytes back and
    comparing SHA-256 (a HEAD/ETag alone is not a SHA-256 proof).

    Create is conditional (`If-None-Match: *`); only a definite NotFound counts
    as absent, any other HEAD error stops the upload, and an existing object is
    verified, never overwritten."""

    ABSENT = ("404", "NoSuchKey", "NotFound")

    def __init__(self, endpoint: str, access_key: str, secret_key: str, bucket: str) -> None:
        import boto3
        from botocore.config import Config

        self.bucket = bucket
        self._s3 = boto3.client(
            "s3", endpoint_url=endpoint, aws_access_key_id=access_key, aws_secret_access_key=secret_key,
            region_name="auto",
            config=Config(retries={"max_attempts": 2}, connect_timeout=5, read_timeout=30,
                          request_checksum_calculation="when_required", response_checksum_validation="when_required"),
        )

    def ensure_bucket(self) -> None:
        try:
            self._s3.head_bucket(Bucket=self.bucket)
        except Exception:
            self._s3.create_bucket(Bucket=self.bucket)

    def exists(self, key: str) -> bool:
        try:
            self._s3.head_object(Bucket=self.bucket, Key=key)
            return True
        except Exception as e:
            if _client_error_code(e) in self.ABSENT:
                return False
            raise StoreError(f"cannot tell whether {key} exists: {type(e).__name__} {_client_error_code(e)}") from e

    def _verify_existing(self, key: str, digest: str) -> str:
        if hashlib.sha256(self.get(key)).hexdigest() != digest:
            raise StoreError(f"object {key} exists with different content")
        return digest

    def put_verified(self, key: str, data: bytes) -> str:
        digest = hashlib.sha256(data).hexdigest()
        if self.exists(key):
            return self._verify_existing(key, digest)
        try:
            self._s3.put_object(Bucket=self.bucket, Key=key, Body=data, IfNoneMatch="*",
                                Metadata={"sha256": digest}, ContentType="application/octet-stream")
        except Exception as e:
            if _client_error_code(e) in ("412", "PreconditionFailed", "ConditionalRequestConflict"):
                return self._verify_existing(key, digest)  # someone created it first
            raise StoreError(f"upload failed: {type(e).__name__} {_client_error_code(e)}") from e
        got = hashlib.sha256(self.get(key)).hexdigest()
        if got != digest:
            raise StoreError("read-back checksum mismatch")
        return got

    def get(self, key: str) -> bytes:
        try:
            return self._s3.get_object(Bucket=self.bucket, Key=key)["Body"].read()
        except Exception as e:
            raise StoreError(f"download failed: {type(e).__name__}") from e

    PRESIGN = {"head": "head_object", "put": "put_object", "get": "get_object"}

    def presign(self, method: str, key: str, expires_s: int = 900) -> dict[str, Any]:
        """A URL for one method on one key (ADR-005: workers hold no store
        credential). PUT is signed with `If-None-Match: *`, so the holder can
        only create, never overwrite; there is no DELETE."""
        params: dict[str, Any] = {"Bucket": self.bucket, "Key": key}
        headers: dict[str, str] = {}
        if method == "put":
            params.update(IfNoneMatch="*", ContentType="application/octet-stream")
            headers = {"If-None-Match": "*", "Content-Type": "application/octet-stream"}
        url = self._s3.generate_presigned_url(self.PRESIGN[method], Params=params, ExpiresIn=expires_s)
        return {"url": url, "headers": headers}


class LocalObjectStore:
    """The object store on this machine's disk, for a one-PC install (local mode).

    Same contract as ObjectStore: write once, verify by reading the bytes back, never
    overwrite, and a key that exists with different content is an error. There is no
    presigning here on purpose — a local install has no remote worker; the coordinator
    itself moves the bytes (pipeline.put_snapshot/get_snapshot).
    """

    def __init__(self, root: Path | str) -> None:
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True, mode=0o700)

    def _path(self, key: str) -> Path:
        # Keys are workspace/profile/snapshot ids; refuse anything that tries to escape.
        if not key or key.startswith("/") or "\\" in key or ":" in key or "\x00" in key or ".." in key.split("/"):
            raise StoreError(f"invalid object key {key!r}")
        root = self.root.resolve()
        target = (root / key).resolve()
        if not target.is_relative_to(root) or target == root:
            raise StoreError(f"invalid object key {key!r}")
        return target

    def exists(self, key: str) -> bool:
        return self._path(key).is_file()

    def get(self, key: str) -> bytes:
        try:
            return self._path(key).read_bytes()
        except OSError as e:
            raise StoreError(f"download failed: {type(e).__name__}") from e

    def _verify_existing(self, key: str, digest: str) -> str:
        if hashlib.sha256(self.get(key)).hexdigest() != digest:
            raise StoreError(f"object {key} exists with different content")
        return digest

    def put_verified(self, key: str, data: bytes) -> str:
        """Write once, verify by reading back, never overwrite.

        The temporary file gets a unique name in the target directory: a shared name let
        one writer's cleanup delete another writer's in-flight bytes, and the old
        `tmp.replace(path)` fallback could overwrite an object that already existed.
        Filesystems without hard links fall back to O_EXCL, which is still write-once."""
        digest = hashlib.sha256(data).hexdigest()
        path = self._path(key)
        if path.exists():
            return self._verify_existing(key, digest)
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
        tmp = Path(tmp_name)
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(data)
                f.flush()
                os.fsync(f.fileno())
            try:
                os.link(tmp, path)      # fails if someone created it first: write-once
            except FileExistsError:
                return self._verify_existing(key, digest)
            except OSError:
                return self._exclusive_write(path, data, digest)
        finally:
            tmp.unlink(missing_ok=True)
        if hashlib.sha256(self.get(key)).hexdigest() != digest:
            raise StoreError("read-back checksum mismatch")
        return digest

    def _exclusive_write(self, path: Path, data: bytes, digest: str) -> str:
        """Fallback for filesystems without hard links: create-exclusive, then write."""
        try:
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        except FileExistsError:
            return self._verify_existing(str(path.relative_to(self.root)), digest)
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        if hashlib.sha256(path.read_bytes()).hexdigest() != digest:
            path.unlink(missing_ok=True)
            raise StoreError("read-back checksum mismatch")
        return digest

    def presign(self, method: str, key: str, expires_s: int = 900) -> dict[str, Any]:
        raise StoreError("a local object store has no presigned URLs")


class _RequestsStoreClient:
    """Lightweight requests.Session adapter matching the subset of httpx.Client used by PresignedStore."""

    def __init__(self, timeout_s: float) -> None:
        import requests

        self._timeout_s = timeout_s
        self._session = requests.Session()

    def request(
        self,
        method: str,
        url: str,
        *,
        headers: dict[str, str] | None = None,
        content: bytes | None = None,
    ) -> Any:
        return self._session.request(
            method,
            url,
            headers=headers,
            data=content,
            timeout=self._timeout_s,
            allow_redirects=False,
        )

    def close(self) -> None:
        self._session.close()


class PresignedStore:
    """The worker's view of the object store: the same write-once, verified
    semantics as ObjectStore, through URLs the coordinator signs per key.
    `presign(key)` returns {"head"|"put"|"get": {"url", "headers"}} for the
    methods this worker may use on that key."""

    def __init__(self, presign: Any, timeout_s: float = 180.0) -> None:
        self._presign = presign
        try:
            import httpx

            self._http: Any = httpx.Client(
                timeout=timeout_s,
                follow_redirects=False,
                limits=httpx.Limits(max_connections=64, max_keepalive_connections=32),
            )
        except ImportError:
            self._http = _RequestsStoreClient(timeout_s)

    def close(self) -> None:
        self._http.close()

    def __enter__(self) -> PresignedStore:
        return self

    def __exit__(self, *_exc: Any) -> None:
        self.close()

    def _call(self, key: str, method: str, data: bytes | None = None) -> Any:
        urls = self._presign(key)
        if method not in urls:
            raise StoreError(f"no {method} access to {key}")
        u = urls[method]
        try:
            return self._http.request(method.upper(), u["url"], headers=u.get("headers") or {}, content=data)
        except Exception as e:
            raise StoreError(f"{method} {key} failed: {type(e).__name__}") from e

    def exists(self, key: str) -> bool:
        r = self._call(key, "head")
        if r.status_code == 200:
            return True
        if r.status_code == 404:
            return False
        raise StoreError(f"cannot tell whether {key} exists: HTTP {r.status_code}")

    def get(self, key: str) -> bytes:
        r = self._call(key, "get")
        if r.status_code != 200:
            raise StoreError(f"download failed: HTTP {r.status_code}")
        return r.content

    def _verify_existing(self, key: str, digest: str) -> str:
        if hashlib.sha256(self.get(key)).hexdigest() != digest:
            raise StoreError(f"object {key} exists with different content")
        return digest

    def put_verified(self, key: str, data: bytes) -> str:
        digest = hashlib.sha256(data).hexdigest()
        if self.exists(key):
            return self._verify_existing(key, digest)
        r = self._call(key, "put", data)
        if r.status_code in (409, 412):
            return self._verify_existing(key, digest)  # someone created it first
        if r.status_code not in (200, 201):
            raise StoreError(f"upload failed: HTTP {r.status_code}")
        got = hashlib.sha256(self.get(key)).hexdigest()
        if got != digest:
            raise StoreError("read-back checksum mismatch")
        return got


@dataclass
class Sealed:
    snapshot_id: UUID
    ciphertext: bytes
    sha256: str
    envelope: dict[str, Any]


def snapshot_aad(workspace_id: str, profile_id: str, snapshot_id: str, identity_version: int) -> bytes:
    return f"{workspace_id}|{profile_id}|{snapshot_id}|{identity_version}".encode()


def seal_snapshot(master_key: bytes, key_version: int, workspace_id: UUID, profile_id: UUID,
                  identity_version: int, plaintext: bytes, snapshot_id: UUID | None = None) -> Sealed:
    sid = snapshot_id or uuid4()
    env = envelope.seal(master_key, key_version, plaintext,
                        snapshot_aad(str(workspace_id), str(profile_id), str(sid), identity_version))
    meta = {"envelope_version": env.version, "key_version": env.key_version,
            "wrapped_dek": env.wrapped_dek.hex(), "dek_nonce": env.dek_nonce.hex(), "nonce": env.nonce.hex(),
            "identity_version": identity_version}
    return Sealed(sid, env.ciphertext, hashlib.sha256(env.ciphertext).hexdigest(), meta)


def seal_with_artifact(artifact: dict[str, Any], workspace_id: UUID, profile_id: UUID, plaintext: bytes) -> Sealed:
    """Seal under the data key the coordinator issued for this operation
    (ADR-005). The envelope carries the coordinator's wrap of that key."""
    sid = UUID(str(artifact["snapshot_id"]))
    env = artifact["envelope"]
    nonce, ciphertext = envelope.seal_with_dek(
        artifact["dek"], plaintext, snapshot_aad(str(workspace_id), str(profile_id), str(sid), env["identity_version"]))
    meta = {**env, "nonce": nonce.hex()}
    return Sealed(sid, ciphertext, hashlib.sha256(ciphertext).hexdigest(), meta)


def open_with_dek(dek: bytes, workspace_id: UUID, profile_id: UUID, snapshot_id: UUID, meta: dict[str, Any],
                  ciphertext: bytes) -> bytes:
    if meta["envelope_version"] != envelope.ENVELOPE_VERSION:
        raise envelope.EnvelopeError(f"unsupported envelope version {meta['envelope_version']}")
    return envelope.open_with_dek(dek, bytes.fromhex(meta["nonce"]), ciphertext,
                                  snapshot_aad(str(workspace_id), str(profile_id), str(snapshot_id),
                                               meta["identity_version"]))


def open_snapshot(master_key: bytes, workspace_id: UUID, profile_id: UUID, snapshot_id: UUID,
                  meta: dict[str, Any], ciphertext: bytes) -> bytes:
    env = envelope.Envelope(meta["envelope_version"], meta["key_version"], bytes.fromhex(meta["wrapped_dek"]),
                            bytes.fromhex(meta["dek_nonce"]), bytes.fromhex(meta["nonce"]), ciphertext)
    return envelope.open_(master_key, env, snapshot_aad(str(workspace_id), str(profile_id), str(snapshot_id),
                                                        meta["identity_version"]))


def object_key(workspace_id: UUID, profile_id: UUID, snapshot_id: UUID) -> str:
    return f"ws/{workspace_id}/profiles/{profile_id}/snapshots/{snapshot_id}.enc"


MANIFEST_KEYS = ("operation_id", "snapshot_id", "profile_id", "ciphertext_sha256", "size", "format", "engine",
                 "engine_build_id", "envelope")


class Quarantine:
    """Durable local copy of an encrypted snapshot until its commit is resolved
    (dir 0700, files 0600), one per data operation.

    Publication is crash-atomic: the ciphertext is written to a temp file,
    fsynced and renamed into place, then the manifest the same way, so a
    manifest only ever names a complete ciphertext. The manifest is immutable;
    every read is checked against its size and SHA-256. A copy that fails the
    check, or a damaged manifest, is moved to `corrupt/` for diagnosis and never
    hides the other pending entries."""

    def __init__(self, root: Path) -> None:
        self.root = root
        root.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.scan_errors: list[dict[str, str]] = []

    @staticmethod
    def _fsync_dir(d: Path) -> None:
        from .. import platform_ops

        platform_ops.fsync_dir(d)

    def _publish(self, path: Path, data: bytes) -> None:
        tmp = path.with_name(f".{path.name}.tmp-{uuid4().hex[:8]}")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
        self._fsync_dir(path.parent)

    def _paths(self, profile_id: Any, operation_id: Any) -> tuple[Path, Path]:
        d = self.root / str(profile_id)
        return d / f"{operation_id}.enc", d / f"{operation_id}.manifest.json"

    @contextlib.contextmanager
    def operation_lock(self, operation_id: Any):
        """One exporter per operation on this worker (flock, released on crash)."""
        d = self.root / "locks"
        from .. import platform_ops

        d.mkdir(exist_ok=True, mode=0o700)
        lock = platform_ops.FileLock(d / f"{operation_id}.lock")
        lock.acquire(blocking=True)
        try:
            yield
        finally:
            lock.release()

    def put(self, manifest: dict[str, Any], ciphertext: bytes) -> None:
        if hashlib.sha256(ciphertext).hexdigest() != manifest["ciphertext_sha256"] or len(ciphertext) != manifest["size"]:
            raise QuarantineCorrupt("ciphertext does not match its manifest")
        enc, man = self._paths(manifest["profile_id"], manifest["operation_id"])
        if man.exists():
            raise StoreError("this operation already has a quarantined artifact; reuse it")
        enc.parent.mkdir(exist_ok=True, mode=0o700)
        self._publish(enc, ciphertext)
        self._publish(man, json.dumps(manifest, default=str, sort_keys=True).encode())

    def _quarantine_bad(self, man: Path, reason: str) -> None:
        bad = self.root / "corrupt" / f"{man.parent.name}-{man.name.split('.')[0]}-{uuid4().hex[:6]}"
        bad.mkdir(parents=True, exist_ok=True, mode=0o700)
        for p in (man, man.with_name(man.name.replace(".manifest.json", ".enc"))):
            if p.exists():
                os.replace(p, bad / p.name)
        (bad / "reason.txt").write_text(reason + "\n")
        self.scan_errors.append({"entry": man.name, "reason": reason})

    def _load(self, man: Path) -> dict[str, Any]:
        manifest = json.loads(man.read_text())
        missing = [k for k in MANIFEST_KEYS if k not in manifest]
        if missing:
            raise ValueError(f"manifest lacks {', '.join(missing)}")
        if not man.with_name(man.name.replace(".manifest.json", ".enc")).exists():
            raise ValueError("ciphertext missing")
        return manifest

    def list(self) -> list[dict[str, Any]]:
        out = []
        for man in sorted(self.root.glob("*/*.manifest.json")):
            if man.parent.name in ("corrupt", "locks"):
                continue
            try:
                out.append(self._load(man))
            except (ValueError, OSError) as e:
                self._quarantine_bad(man, f"unreadable manifest: {type(e).__name__}: {e}")
        return out

    def get(self, operation_id: Any) -> dict[str, Any] | None:
        for man in self.root.glob(f"*/{operation_id}.manifest.json"):
            try:
                return self._load(man)
            except (ValueError, OSError) as e:
                self._quarantine_bad(man, f"unreadable manifest: {type(e).__name__}: {e}")
        return None

    def read(self, manifest: dict[str, Any]) -> bytes:
        """The ciphertext, verified against the immutable manifest."""
        enc, man = self._paths(manifest["profile_id"], manifest["operation_id"])
        data = enc.read_bytes()
        if len(data) != manifest["size"] or hashlib.sha256(data).hexdigest() != manifest["ciphertext_sha256"]:
            self._quarantine_bad(man, "ciphertext does not match the manifest (size or sha256)")
            raise QuarantineCorrupt(f"quarantined copy of operation {manifest['operation_id']} is damaged")
        return data

    def remove(self, manifest: dict[str, Any]) -> None:
        enc, man = self._paths(manifest["profile_id"], manifest["operation_id"])
        man.unlink(missing_ok=True)  # manifest first: a lone .enc is never treated as pending
        enc.unlink(missing_ok=True)


def b64(data: bytes) -> str:
    return base64.b64encode(data).decode()
