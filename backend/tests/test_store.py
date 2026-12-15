"""Object store and quarantine rules that need no services (REVIEW_V4_FOLLOWUP §3)."""

from __future__ import annotations

import hashlib
import io
import json
import uuid

import pytest
from botocore.exceptions import ClientError

from profilehub.coordinator.store import ObjectStore, Quarantine, QuarantineCorrupt, StoreError


def _err(code: str, status: int) -> ClientError:
    return ClientError({"Error": {"Code": code}, "ResponseMetadata": {"HTTPStatusCode": status}}, "op")


class FakeS3:
    def __init__(self, head_error: ClientError | None = None, put_error: ClientError | None = None):
        self.blobs: dict[str, bytes] = {}
        self.head_error, self.put_error = head_error, put_error
        self.puts: list[dict] = []

    def head_object(self, *, Bucket, Key):
        if self.head_error is not None:
            raise self.head_error
        if Key not in self.blobs:
            raise _err("404", 404)
        return {}

    def put_object(self, *, Bucket, Key, Body, **kw):
        self.puts.append({"Key": Key, **kw})
        if self.put_error is not None:
            raise self.put_error
        self.blobs[Key] = Body

    def get_object(self, *, Bucket, Key):
        return {"Body": io.BytesIO(self.blobs[Key])}


def store_with(fake: FakeS3) -> ObjectStore:
    s = object.__new__(ObjectStore)
    s.bucket, s._s3 = "test", fake
    return s


@pytest.mark.parametrize("code,status", [("500", 500), ("AccessDenied", 403), ("SlowDown", 503)])
def test_a_head_error_that_is_not_not_found_never_leads_to_a_put(code, status):
    fake = FakeS3(head_error=_err(code, status))
    with pytest.raises(StoreError, match="cannot tell"):
        store_with(fake).put_verified("k", b"data")
    assert fake.puts == []


def test_create_is_conditional_and_read_back_verified():
    fake = FakeS3()
    digest = store_with(fake).put_verified("k", b"data")
    assert digest == hashlib.sha256(b"data").hexdigest()
    assert fake.puts[0]["IfNoneMatch"] == "*"


def test_an_existing_object_is_verified_never_overwritten():
    fake = FakeS3()
    fake.blobs["k"] = b"other"
    with pytest.raises(StoreError, match="different content"):
        store_with(fake).put_verified("k", b"data")
    assert fake.puts == [] and fake.blobs["k"] == b"other"
    fake.blobs["k"] = b"data"
    assert store_with(fake).put_verified("k", b"data") == hashlib.sha256(b"data").hexdigest()


def test_losing_a_conditional_create_race_verifies_the_winner():
    fake = FakeS3(put_error=_err("PreconditionFailed", 412))
    s = store_with(fake)
    fake.head_error = None
    real_head = fake.head_object

    def head_then_appear(*, Bucket, Key):
        r = real_head(Bucket=Bucket, Key=Key)  # absent at HEAD time...
        return r

    fake.head_object = head_then_appear
    fake.blobs_after = b"data"

    def put_conflict(*, Bucket, Key, Body, **kw):
        fake.blobs[Key] = b"data"  # ...another writer created it first
        raise _err("PreconditionFailed", 412)

    fake.put_object = put_conflict
    assert s.put_verified("k", b"data") == hashlib.sha256(b"data").hexdigest()


def _manifest(data: bytes, **over) -> dict:
    return {"operation_id": str(uuid.uuid4()), "snapshot_id": str(uuid.uuid4()), "profile_id": str(uuid.uuid4()),
            "ciphertext_sha256": hashlib.sha256(data).hexdigest(), "size": len(data), "format": "f", "engine": "e",
            "engine_build_id": "b", "envelope": {}, **over}


def test_quarantine_refuses_bytes_that_do_not_match_the_manifest(tmp_path):
    q = Quarantine(tmp_path)
    with pytest.raises(QuarantineCorrupt):
        q.put(_manifest(b"abc"), b"abd")
    assert q.list() == []


def test_a_lone_ciphertext_without_manifest_is_not_pending(tmp_path):
    q = Quarantine(tmp_path)
    m = _manifest(b"abc")
    d = tmp_path / m["profile_id"]
    d.mkdir()
    (d / f"{m['operation_id']}.enc").write_bytes(b"abc")  # crash after the ciphertext, before the manifest
    (d / f".{m['operation_id']}.manifest.json.tmp-1234").write_bytes(b"{")  # half-written temp file
    assert q.list() == [] and q.scan_errors == []


def test_damaged_manifests_are_isolated_and_do_not_hide_other_entries(tmp_path):
    q = Quarantine(tmp_path)
    good = _manifest(b"good")
    q.put(good, b"good")
    broken = _manifest(b"x")
    d = tmp_path / broken["profile_id"]
    d.mkdir()
    (d / f"{broken['operation_id']}.manifest.json").write_text("{not json")
    lonely = _manifest(b"y")
    d2 = tmp_path / lonely["profile_id"]
    d2.mkdir()
    (d2 / f"{lonely['operation_id']}.manifest.json").write_text(json.dumps(lonely))  # its .enc is missing
    assert [m["operation_id"] for m in q.list()] == [good["operation_id"]]
    assert len(q.scan_errors) == 2 and len(list((tmp_path / "corrupt").iterdir())) == 2
    assert q.read(good) == b"good"


def test_a_second_artifact_for_one_operation_is_refused(tmp_path):
    q = Quarantine(tmp_path)
    m = _manifest(b"one")
    q.put(m, b"one")
    with pytest.raises(StoreError, match="reuse"):
        q.put({**m, "snapshot_id": str(uuid.uuid4())}, b"one")
