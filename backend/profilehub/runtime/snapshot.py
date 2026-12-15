"""Pack and unpack a stopped profile directory (ADR-003).

Runs inside the runtime image with the profile volume mounted, so the agent
never needs to understand engine file layouts:

    python -m profilehub.runtime.snapshot pack   <engine> <profile_dir> [expected-receipt-json] > archive.tar
    python -m profilehub.runtime.snapshot unpack <engine> <profile_dir>  < archive.tar

`pack` needs the runner's clean-close receipt, for this build, and matching
what the agent expects (profile, runtime, generation, identity, boot): a
receipt from another run never vouches for this one (V4-02). The volume is
mounted read-only for it. `unpack` extracts into a staging directory, checks
engine, format, build, file count, size and the content digest, and only then
publishes; a refused archive leaves the target empty (V4-03). Encryption
happens in the agent, never in the container.
"""

from __future__ import annotations

import fnmatch
import hashlib
import io
import json
import os
import shutil
import sys
import tarfile
from pathlib import Path

from ..engines import get_provider
from .runner import CLEAN_MARKER

MANIFEST = ".ph-snapshot.json"
STAGING = ".ph-staging"
MAX_FILES = 200_000
MAX_BYTES = 20 * 1024**3
RECEIPT_KEYS = ("runtime_id", "profile_id", "fencing_token", "identity_checksum", "boot_id")


class SnapshotError(RuntimeError):
    pass


def _excluded(rel: str, patterns: tuple[str, ...]) -> bool:
    parts = rel.split("/")
    for pattern in patterns:
        if "/" in pattern:
            if fnmatch.fnmatch(rel, pattern) or any(
                fnmatch.fnmatch("/".join(parts[: i + 1]), pattern) for i in range(len(parts))
            ):
                return True
        elif any(fnmatch.fnmatch(p, pattern) for p in parts):
            return True
    return False


def _content_digest(root: Path, rels: list[str]) -> tuple[str, int, int]:
    digest = hashlib.sha256()
    files = total = 0
    for rel in rels:
        data = (root / rel).read_bytes()
        digest.update(rel.encode() + b"\0" + hashlib.sha256(data).digest())
        files += 1
        total += len(data)
    return digest.hexdigest(), files, total


def pack(engine: str, profile_dir: Path, out: io.BufferedIOBase, expected: dict | None = None) -> dict:
    provider = get_provider(engine)
    marker_path = profile_dir / CLEAN_MARKER
    if not marker_path.exists():
        raise SnapshotError("no clean-close marker: the runtime did not close cleanly (recovery path)")
    marker = json.loads(marker_path.read_text())
    if marker.get("engine") != engine:
        raise SnapshotError(f"clean-close marker is for {marker.get('engine')}, not {engine}")
    if marker.get("build") != provider.build.id or marker.get("clean") is not True:
        raise SnapshotError(f"clean-close marker is for build {marker.get('build')}, this image is {provider.build.id}")
    for key in RECEIPT_KEYS if expected is not None else ():
        if marker.get(key) != expected.get(key):
            raise SnapshotError(f"clean-close receipt does not belong to this close: {key} differs")
    locks = provider.lock_files(profile_dir)
    if locks:
        raise SnapshotError(f"profile is not cleanly closed (lock files: {', '.join(locks)})")
    patterns = provider.session_exclusions()
    files = 0
    total = 0
    digest = hashlib.sha256()
    with tarfile.open(fileobj=out, mode="w|", format=tarfile.PAX_FORMAT) as tar:
        # Ordered by the relative path string: the same order unpack verifies in.
        for path in sorted(profile_dir.rglob("*"), key=lambda q: q.relative_to(profile_dir).as_posix()):
            rel = path.relative_to(profile_dir).as_posix()
            if rel in (MANIFEST, CLEAN_MARKER) or _excluded(rel, patterns):
                continue
            if path.is_symlink() or not (path.is_file() or path.is_dir()):
                continue  # sockets, fifos and links are runtime artefacts
            info = tar.gettarinfo(str(path), arcname=rel)
            info.uid = info.gid = 0
            info.uname = info.gname = ""
            if path.is_file():
                data = path.read_bytes()
                digest.update(rel.encode() + b"\0" + hashlib.sha256(data).digest())
                files += 1
                total += len(data)
                tar.addfile(info, io.BytesIO(data))
            else:
                tar.addfile(info)
        manifest = {
            "engine": engine,
            "build": provider.build.id,
            "format": provider.build.snapshot_format,
            "files": files,
            "bytes": total,
            "content_sha256": digest.hexdigest(),
            "clean_close": marker,
        }
        blob = json.dumps(manifest, sort_keys=True).encode()
        info = tarfile.TarInfo(MANIFEST)
        info.size = len(blob)
        tar.addfile(info, io.BytesIO(blob))
    return manifest


def unpack(engine: str, profile_dir: Path, src: io.BufferedIOBase) -> dict:
    provider = get_provider(engine)
    profile_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    if any(profile_dir.iterdir()):
        raise SnapshotError("restore target is not empty")
    staging = profile_dir / STAGING
    staging.mkdir(mode=0o700)
    try:
        manifest = None
        files = total = 0
        with tarfile.open(fileobj=src, mode="r|") as tar:
            for member in tar:
                if member.name == MANIFEST:
                    manifest = json.loads(tar.extractfile(member).read())
                    continue
                if not (member.isfile() or member.isdir()):
                    raise SnapshotError(f"unexpected member type: {member.name}")
                if member.name.split("/")[0] in (STAGING, MANIFEST, CLEAN_MARKER):
                    raise SnapshotError(f"reserved name in archive: {member.name}")
                if member.isfile():
                    files += 1
                    total += member.size
                    if files > MAX_FILES or total > MAX_BYTES:
                        raise SnapshotError("archive exceeds the restore limits")
                tar.extract(member, staging, filter="data")
        if manifest is None:
            raise SnapshotError("archive has no manifest")
        if manifest.get("engine") != engine or manifest.get("format") != provider.build.snapshot_format:
            raise SnapshotError(
                f"snapshot is {manifest.get('engine')}/{manifest.get('format')}, "
                f"runtime is {engine}/{provider.build.snapshot_format}"
            )
        if manifest.get("build") != provider.build.id:
            raise SnapshotError(f"snapshot is build {manifest.get('build')}, runtime is {provider.build.id}: "
                                "an approved migration is required")
        rels = sorted(p.relative_to(staging).as_posix() for p in staging.rglob("*") if p.is_file())
        content, n_files, n_bytes = _content_digest(staging, rels)
        if (content, n_files, n_bytes) != (manifest.get("content_sha256"), manifest.get("files"), manifest.get("bytes")):
            raise SnapshotError("restored content does not match the snapshot manifest")
        for path in staging.rglob("*"):
            path.chmod(0o700 if path.is_dir() else 0o600)
        for entry in list(staging.iterdir()):  # publish only after every check passed
            os.replace(entry, profile_dir / entry.name)
        staging.rmdir()
        return manifest
    except Exception:
        shutil.rmtree(staging, ignore_errors=True)
        raise


def main(argv: list[str]) -> int:
    if len(argv) not in (3, 4) or argv[0] not in ("pack", "unpack"):
        print("usage: snapshot pack <engine> <profile_dir> [expected-json] | unpack <engine> <profile_dir>",
              file=sys.stderr)
        return 2
    action, engine, directory = argv[:3]
    expected = json.loads(argv[3]) if len(argv) == 4 else None
    try:
        if action == "pack":
            manifest = pack(engine, Path(directory), sys.stdout.buffer, expected)
        else:
            manifest = unpack(engine, Path(directory), sys.stdin.buffer)
    except SnapshotError as e:
        print(json.dumps({"error": str(e)}), file=sys.stderr)
        return 1
    print(json.dumps(manifest), file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
