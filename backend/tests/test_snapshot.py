"""Snapshot pack/unpack guards (REVIEW_V4 V4-02/V4-03, REVIEW_V5 §4), no browser needed."""

from __future__ import annotations

import io
import json
import tarfile

import pytest

from profilehub.engines import get_provider
from profilehub.runtime import snapshot as S
from profilehub.runtime.runner import CLEAN_MARKER

ENGINE = "camoufox"
BUILD = get_provider(ENGINE).build.id


def receipt(**over) -> dict:
    return {"receipt_version": 1, "clean": True, "engine": ENGINE, "build": BUILD, "runtime_id": "rt-A",
            "profile_id": "p-1", "fencing_token": 3, "identity_checksum": "c" * 64, "boot_id": "boot-1", **over}


def profile(tmp_path, with_receipt: dict | None) -> object:
    d = tmp_path / "profile"
    (d / "storage" / "default").mkdir(parents=True)
    (d / "cookies.sqlite").write_bytes(b"cookie-db")
    (d / "storage" / "default" / "ls.sqlite").write_bytes(b"local-storage")
    (d / "a.b").write_bytes(b"dot")  # sorts differently as a path and as a string
    (d / "a").mkdir()
    (d / "a" / "b").write_bytes(b"nested")
    if with_receipt is not None:
        (d / CLEAN_MARKER).write_text(json.dumps(with_receipt))
    return d


def expected(r: dict) -> dict:
    return {k: r[k] for k in S.RECEIPT_KEYS}


def test_pack_needs_the_receipt_of_this_close(tmp_path):
    r = receipt()
    d = profile(tmp_path, r)
    out = io.BytesIO()
    manifest = S.pack(ENGINE, d, out, expected(r))
    assert manifest["clean_close"] == r and manifest["files"] == 4
    again = S.pack(ENGINE, d, io.BytesIO(), expected(r))  # retrying the same close is idempotent
    assert again["content_sha256"] == manifest["content_sha256"]


@pytest.mark.parametrize("field", ["runtime_id", "fencing_token", "identity_checksum", "boot_id", "profile_id"])
def test_a_receipt_from_another_run_never_vouches_for_this_one(tmp_path, field):
    r = receipt()
    d = profile(tmp_path, r)
    attempt_b = {**expected(r), field: "other" if field != "fencing_token" else 4}
    with pytest.raises(S.SnapshotError, match=field):
        S.pack(ENGINE, d, io.BytesIO(), attempt_b)


def test_a_receipt_written_by_another_build_is_refused(tmp_path):
    r = receipt(build="camoufox@older+a1")
    with pytest.raises(S.SnapshotError, match="build"):
        S.pack(ENGINE, profile(tmp_path, r), io.BytesIO(), expected(r))


def test_after_a_new_attempt_removed_the_marker_nothing_is_packed(tmp_path):
    r = receipt()
    d = profile(tmp_path, r)
    (d / CLEAN_MARKER).unlink()  # attempt B started (the runner removes the marker first), then failed
    with pytest.raises(S.SnapshotError, match="no clean-close marker"):
        S.pack(ENGINE, d, io.BytesIO(), expected(receipt(runtime_id="rt-B")))


def _archive(tmp_path) -> bytes:
    r = receipt()
    out = io.BytesIO()
    S.pack(ENGINE, profile(tmp_path, r), out, expected(r))
    return out.getvalue()


def _rewrite(data: bytes, edit) -> bytes:
    src = tarfile.open(fileobj=io.BytesIO(data), mode="r")
    out = io.BytesIO()
    with tarfile.open(fileobj=out, mode="w", format=tarfile.PAX_FORMAT) as dst:
        for m in src.getmembers():
            payload = src.extractfile(m).read() if m.isfile() else None
            m, payload = edit(m, payload)
            if payload is not None:
                m.size = len(payload)
            dst.addfile(m, io.BytesIO(payload) if payload is not None else None)
    return out.getvalue()


def test_unpack_restores_and_verifies(tmp_path):
    data = _archive(tmp_path)
    target = tmp_path / "restore"
    manifest = S.unpack(ENGINE, target, io.BytesIO(data))
    assert (target / "cookies.sqlite").read_bytes() == b"cookie-db" and (target / "a" / "b").read_bytes() == b"nested"
    assert manifest["build"] == BUILD and not (target / S.STAGING).exists()


@pytest.mark.parametrize("damage", ["content", "build", "engine", "missing_file"])
def test_a_refused_restore_leaves_the_target_empty(tmp_path, damage):
    data = _archive(tmp_path)

    def edit(m, payload):
        if m.name == "cookies.sqlite" and damage == "content":
            return m, b"tampered-db"
        if m.name == S.MANIFEST and damage in ("build", "engine"):
            doc = json.loads(payload)
            doc["build" if damage == "build" else "engine"] = "other@1" if damage == "build" else "fingerprint_chromium"
            return m, json.dumps(doc).encode()
        return m, payload

    if damage == "missing_file":
        src = tarfile.open(fileobj=io.BytesIO(data), mode="r")
        out = io.BytesIO()
        with tarfile.open(fileobj=out, mode="w", format=tarfile.PAX_FORMAT) as dst:
            for m in src.getmembers():
                if m.name != "a.b":
                    dst.addfile(m, src.extractfile(m) if m.isfile() else None)
        data = out.getvalue()
    else:
        data = _rewrite(data, edit)
    target = tmp_path / "restore"
    with pytest.raises(S.SnapshotError):
        S.unpack(ENGINE, target, io.BytesIO(data))
    assert list(target.iterdir()) == []  # nothing published, staging removed


def test_restore_limits(tmp_path, monkeypatch):
    data = _archive(tmp_path)
    monkeypatch.setattr(S, "MAX_FILES", 2)
    target = tmp_path / "restore"
    with pytest.raises(S.SnapshotError, match="limits"):
        S.unpack(ENGINE, target, io.BytesIO(data))
    assert list(target.iterdir()) == []
