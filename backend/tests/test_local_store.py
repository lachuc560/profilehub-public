"""The local object store is write-once, even under concurrency (review 20/11, item 2)."""
from __future__ import annotations

import hashlib
import threading

import pytest

from profilehub.coordinator.store import LocalObjectStore, StoreError

KEY = "ws-1/profiles/p-1/snapshots/s-1.enc"


def test_a_write_leaves_no_temporary_file_behind(tmp_path):
    store = LocalObjectStore(tmp_path)
    store.put_verified(KEY, b"payload")
    files = sorted(p.name for p in (tmp_path / "ws-1/profiles/p-1/snapshots").iterdir())
    assert files == ["s-1.enc"], files


def test_two_writers_of_the_same_key_leave_one_intact_object(tmp_path):
    """Same key, same bytes, two threads: the old code shared one `.tmp` path and could
    interleave writes, and its `tmp.replace()` fallback overwrote an existing object."""
    store = LocalObjectStore(tmp_path)
    data = b"x" * (1 << 20)
    digest = hashlib.sha256(data).hexdigest()
    results: list[str] = []
    errors: list[BaseException] = []
    start = threading.Barrier(2)

    def writer() -> None:
        start.wait()
        try:
            results.append(store.put_verified(KEY, data))
        except BaseException as exc:  # noqa: BLE001 - the test asserts on it
            errors.append(exc)

    threads = [threading.Thread(target=writer) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(10)

    assert not errors, errors
    assert results == [digest, digest]
    assert store.get(KEY) == data
    leftovers = [p.name for p in (tmp_path / "ws-1/profiles/p-1/snapshots").iterdir() if p.suffix != ".enc"]
    assert leftovers == [], f"temporary files left behind: {leftovers}"


def test_a_loser_never_damages_the_winners_object(tmp_path):
    """Both threads must not share one temp path: the loser's cleanup used to delete the
    winner's in-flight file, and the `tmp.replace()` fallback overwrote stored objects."""
    import os

    store = LocalObjectStore(tmp_path)
    key_two = "ws-1/profiles/p-1/snapshots/s-2.enc"
    start = threading.Barrier(2)
    outcome: list[tuple[str, object]] = []

    def writer(payload: bytes) -> None:
        start.wait()
        try:
            outcome.append(("ok", store.put_verified(key_two, payload)))
        except StoreError as exc:
            outcome.append(("err", str(exc)))

    threads = [threading.Thread(target=writer, args=(payload,)) for payload in (b"A" * 4096, b"B" * 4096)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(10)

    winners = [o for o in outcome if o[0] == "ok"]
    assert len(winners) == 1, outcome
    stored = store.get(key_two)
    assert stored in (b"A" * 4096, b"B" * 4096)
    assert hashlib.sha256(stored).hexdigest() == winners[0][1]  # the winner's digest, verified
    assert [o for o in outcome if o[0] == "err"], "the loser must be told the key differs"
    leftovers = [p.name for p in (tmp_path / "ws-1/profiles/p-1/snapshots").iterdir() if p.name.endswith(".tmp")]
    assert leftovers == [], leftovers


def test_an_existing_key_with_other_content_is_never_overwritten(tmp_path):
    store = LocalObjectStore(tmp_path)
    store.put_verified(KEY, b"first")
    with pytest.raises(StoreError):
        store.put_verified(KEY, b"second")
    assert store.get(KEY) == b"first"


def test_the_same_bytes_twice_is_a_no_op(tmp_path):
    store = LocalObjectStore(tmp_path)
    first = store.put_verified(KEY, b"payload")
    assert store.put_verified(KEY, b"payload") == first
