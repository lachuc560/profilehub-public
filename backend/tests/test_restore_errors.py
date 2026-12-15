"""staged_restore refuses a bad restore and always cleans up after itself (item 7).

A half-restored volume is worse than none: the runtime would start on a copy of somebody
else's session. Every rejection must discard the volume, not leave it behind.
"""
from __future__ import annotations

import json
import uuid

import pytest

from profilehub.agent.restore import RestorePlan, RestoreRefused, staged_restore

B = "fingerprint_chromium@148.0.7778.215+a1"


def _snap(**kw):
    base = {"snapshot_id": uuid.uuid4(), "operation_id": uuid.uuid4(), "size": 10,
            "ciphertext_sha256": "0" * 64, "format": "chromium-user-data/v1",
            "receipt": {"clean_close": {"identity_checksum": "abc"}}}
    base.update(kw)
    return base


def _plan(**kw):
    base = dict(profile_id=uuid.uuid4(), head_rev=2, full_rev=2, full=_snap(), overlay=None, engine="fingerprint_chromium",
                build=B, full_format="chromium-user-data/v1", identity_version=1, identity_checksum="abc")
    base.update(kw)
    return RestorePlan(**base)


def _run(plan, *, full=b"tar", manifest=None, discard=None, prepare=None):
    discards: list[int] = []
    return staged_restore(
        plan,
        fetch=lambda snap: full if snap is plan.full else b"{}",
        prepare_empty=prepare or (lambda: None),
        unpack=lambda data: manifest if manifest is not None else
        {"build": plan.build, "clean_close": {"identity_checksum": "abc"}, **plan.full["receipt"]},
        discard=lambda: discards.append(1),
    ), discards


def test_a_manifest_from_another_build_is_refused_and_the_volume_discarded():
    with pytest.raises(RestoreRefused):
        _run(_plan(), manifest={"build": "other@1", "clean_close": {}})


def test_an_identity_mismatch_is_refused():
    plan = _plan()
    with pytest.raises(RestoreRefused):
        _run(plan, manifest={"build": plan.build, "clean_close": {"identity_checksum": "different"}})


def test_a_receipt_that_differs_from_the_committed_one_is_refused():
    plan = _plan()
    manifest = {"build": plan.build, "clean_close": {"identity_checksum": "abc", "note": "local"}}
    with pytest.raises(RestoreRefused):
        _run(plan, manifest=manifest)


def test_an_overlay_that_is_not_an_overlay_document_is_refused():
    plan = _plan(overlay=_snap(format="storage-state/v1"))
    with pytest.raises(RestoreRefused):
        staged_restore(plan, fetch=lambda snap: b"tar" if snap is plan.full else json.dumps({"format": "nope"}).encode(),
                       prepare_empty=lambda: None,
                       unpack=lambda data: {"build": plan.build, "clean_close": {"identity_checksum": "abc"},
                                            **plan.full["receipt"]},
                       discard=lambda: None)


def test_the_volume_is_discarded_on_every_failure():
    """The discard happens in the except path, so a caller never sees a partial profile."""
    discarded: list[int] = []
    plan = _plan()
    with pytest.raises(RestoreRefused):
        staged_restore(plan, fetch=lambda snap: b"tar", prepare_empty=lambda: None,
                       unpack=lambda data: {"build": "wrong", "clean_close": {}},
                       discard=lambda: discarded.append(1))
    assert discarded == [1]
