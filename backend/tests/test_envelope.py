"""The snapshot envelope must refuse anything it cannot vouch for (review 20/11, item 7).

AAD is `workspace|profile|snapshot|identity_version`; the DEK is per operation and wrapped
by the master key. These tests pin the four ways a wrong reader could otherwise get bytes.
"""
from __future__ import annotations

import dataclasses

import pytest

from profilehub.security import envelope as E

AAD = b"ws-1|profile-1|snap-1|3"
MASTER = b"0" * 32


def test_the_round_trip_returns_the_plaintext():
    env = E.seal(MASTER, 1, b"cookies and history", AAD)
    assert E.open_(MASTER, env, AAD) == b"cookies and history"


def test_a_different_aad_is_refused():
    env = E.seal(MASTER, 1, b"x", AAD)
    with pytest.raises(E.EnvelopeError):
        E.open_(MASTER, env, b"ws-2|profile-1|snap-1|3")


def test_one_flipped_bit_is_refused():
    env = E.seal(MASTER, 1, b"x" * 64, AAD)
    tampered = bytearray(env.ciphertext)
    tampered[10] ^= 0x01
    with pytest.raises(E.EnvelopeError):
        E.open_(MASTER, dataclasses.replace(env, ciphertext=bytes(tampered)), AAD)


def test_the_wrong_master_key_is_refused():
    env = E.seal(MASTER, 1, b"x", AAD)
    with pytest.raises(E.EnvelopeError):
        E.open_(b"1" * 32, env, AAD)


def test_an_unknown_envelope_version_is_refused_before_decrypting():
    env = E.seal(MASTER, 1, b"x", AAD)
    with pytest.raises(E.EnvelopeError) as exc:
        E.open_(MASTER, dataclasses.replace(env, version=env.version + 1), AAD)
    assert "version" in str(exc.value)


def test_a_worker_side_dek_rejects_a_foreign_nonce():
    dek = E.new_dek()
    nonce, ciphertext = E.seal_with_dek(dek, b"payload", AAD)
    with pytest.raises(E.EnvelopeError):
        E.open_with_dek(dek, bytes(12), ciphertext, AAD)
    assert E.open_with_dek(dek, nonce, ciphertext, AAD) == b"payload"
