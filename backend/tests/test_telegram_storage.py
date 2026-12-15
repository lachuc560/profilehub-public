"""Unit tests for Telegram Cloud Storage (chunking, HMAC presign, HybridObjectStore)."""

from __future__ import annotations

import hashlib
import time
from pathlib import Path
from uuid import uuid4

from profilehub.coordinator.store import LocalObjectStore
from profilehub.services.telegram_storage import (
    HybridObjectStore,
    parse_key_ids,
    sign_blob_params,
    split_chunks,
    verify_blob_sig,
)


def test_split_chunks_and_reassembly() -> None:
    raw = b"A" * 1000 + b"B" * 1000 + b"C" * 500
    parts = split_chunks(raw, chunk_size=1000)
    assert len(parts) == 3
    assert [len(p) for p in parts] == [1000, 1000, 500]
    assert b"".join(parts) == raw
    assert hashlib.sha256(b"".join(parts)).hexdigest() == hashlib.sha256(raw).hexdigest()


def test_parse_key_ids_and_hmac_blob_sig() -> None:
    ws, pid, sid = uuid4(), uuid4(), uuid4()
    key = f"ws/{ws}/profiles/{pid}/snapshots/{sid}.enc"
    assert parse_key_ids(key) == (ws, pid, sid)
    assert parse_key_ids("bad/key") == (None, None, None)

    mk = b"0123456789abcdef0123456789abcdef"
    exp = int(time.time()) + 300
    sig = sign_blob_params(mk, "put", key, exp)
    assert verify_blob_sig(mk, "put", key, exp, sig) is True
    assert verify_blob_sig(mk, "get", key, exp, sig) is False
    assert verify_blob_sig(mk, "put", key, exp - 600, sig) is False
    assert verify_blob_sig(mk, "put", key, exp, "0" * 64) is False


def test_hybrid_store_routes_and_falls_back(tmp_path: Path, monkeypatch) -> None:
    local = LocalObjectStore(tmp_path / "local")
    mk = b"0123456789abcdef0123456789abcdef"
    hybrid = HybridObjectStore(local, "postgresql://unused", mk)

    ws, pid, sid_s3, sid_tg = uuid4(), uuid4(), uuid4(), uuid4()
    s3_key = f"ws/{ws}/profiles/{pid}/snapshots/{sid_s3}.enc"
    tg_key = f"ws/{ws}/profiles/{pid}/snapshots/{sid_tg}.enc"

    # Existing S3/local object is still readable when Telegram is not storing it
    local.put_verified(s3_key, b"s3-snapshot-bytes")
    tg_store: dict[str, bytes] = {}
    monkeypatch.setattr(hybrid.tg, "has_object", lambda k: k in tg_store)
    monkeypatch.setattr(hybrid.tg, "workspace_backend", lambda _w: "telegram")
    monkeypatch.setattr(hybrid.tg, "upload", lambda k, d: tg_store.__setitem__(k, d) or hashlib.sha256(d).hexdigest())
    monkeypatch.setattr(hybrid.tg, "download", lambda k: tg_store[k])

    assert hybrid.exists(s3_key) is True
    assert hybrid.get(s3_key) == b"s3-snapshot-bytes"

    # New write routes to Telegram when workspace backend is 'telegram'
    digest = hybrid.put_verified(tg_key, b"tg-snapshot-bytes")
    assert digest == hashlib.sha256(b"tg-snapshot-bytes").hexdigest()
    assert tg_key in tg_store
    assert hybrid.exists(tg_key) is True
    assert hybrid.get(tg_key) == b"tg-snapshot-bytes"

    # Presign generates signed coordinator URL for Telegram objects
    signed = hybrid.presign("get", tg_key, 120, base_url="http://127.0.0.1:18081")
    assert signed["url"].startswith("http://127.0.0.1:18081/worker/v1/objects/blob?")

    # Brand-new snapshot key (not yet uploaded) must ALSO route HEAD/PUT/GET through /worker/v1/objects/blob
    new_key = f"ws/{ws}/profiles/{pid}/snapshots/{uuid4()}.enc"
    for m in ("head", "put", "get"):
        u = hybrid.presign(m, new_key, 120, base_url="https://example.ts.net")
        assert u["url"].startswith("https://example.ts.net/worker/v1/objects/blob?"), (m, u)


def test_hybrid_store_presign_falls_back_to_blob_proxy_for_local_store(tmp_path: Path, monkeypatch) -> None:
    local = LocalObjectStore(tmp_path / "local")
    mk = b"0123456789abcdef0123456789abcdef"
    hybrid = HybridObjectStore(local, "postgresql://unused", mk)

    ws, pid, sid = uuid4(), uuid4(), uuid4()
    key = f"ws/{ws}/profiles/{pid}/snapshots/{sid}.enc"
    monkeypatch.setattr(hybrid.tg, "has_object", lambda _k: False)
    monkeypatch.setattr(hybrid.tg, "workspace_backend", lambda _w: "s3")

    for m in ("head", "put", "get"):
        signed = hybrid.presign(m, key, 120, base_url="https://profile.example.com")
        assert signed["url"].startswith("https://profile.example.com/worker/v1/objects/blob?"), (m, signed)
