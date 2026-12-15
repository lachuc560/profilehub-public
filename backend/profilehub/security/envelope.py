"""AES-256-GCM envelope encryption for secrets and snapshots.

Each item gets its own random data key (DEK). The DEK is wrapped with the
master key (also AES-256-GCM) and stored next to the ciphertext. The AAD binds
the ciphertext to where it belongs, so a value moved to another row, kind or
profile fails to decrypt instead of being accepted.
"""

from __future__ import annotations

import os
from dataclasses import dataclass

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

ENVELOPE_VERSION = 1


class EnvelopeError(RuntimeError):
    pass


@dataclass(frozen=True)
class Envelope:
    version: int
    key_version: int
    wrapped_dek: bytes
    dek_nonce: bytes
    nonce: bytes
    ciphertext: bytes  # includes the 16-byte GCM tag


def new_dek() -> bytes:
    return AESGCM.generate_key(bit_length=256)


def wrap_dek(master_key: bytes, dek: bytes, aad: bytes) -> tuple[bytes, bytes]:
    """(dek_nonce, wrapped_dek); the wrap is bound to the same AAD as the data."""
    dek_nonce = os.urandom(12)
    return dek_nonce, AESGCM(master_key).encrypt(dek_nonce, dek, b"dek|" + aad)


def unwrap_dek(master_key: bytes, dek_nonce: bytes, wrapped_dek: bytes, aad: bytes) -> bytes:
    try:
        return AESGCM(master_key).decrypt(dek_nonce, wrapped_dek, b"dek|" + aad)
    except Exception as e:
        raise EnvelopeError("cannot unwrap the data key: wrong key or wrong binding") from e


def seal_with_dek(dek: bytes, plaintext: bytes, aad: bytes) -> tuple[bytes, bytes]:
    """(nonce, ciphertext) under a data key issued by the coordinator (ADR-005):
    the sealing side never holds the master key."""
    nonce = os.urandom(12)
    return nonce, AESGCM(dek).encrypt(nonce, plaintext, aad)


def open_with_dek(dek: bytes, nonce: bytes, ciphertext: bytes, aad: bytes) -> bytes:
    try:
        return AESGCM(dek).decrypt(nonce, ciphertext, aad)
    except Exception as e:  # InvalidTag: wrong key, wrong AAD or tampered data
        raise EnvelopeError("cannot decrypt: wrong key, wrong binding or tampered data") from e


def seal(master_key: bytes, key_version: int, plaintext: bytes, aad: bytes) -> Envelope:
    dek = new_dek()
    nonce, ciphertext = seal_with_dek(dek, plaintext, aad)
    dek_nonce, wrapped = wrap_dek(master_key, dek, aad)
    return Envelope(ENVELOPE_VERSION, key_version, wrapped, dek_nonce, nonce, ciphertext)


def open_(master_key: bytes, env: Envelope, aad: bytes) -> bytes:
    if env.version != ENVELOPE_VERSION:
        raise EnvelopeError(f"unsupported envelope version {env.version}")
    try:
        dek = AESGCM(master_key).decrypt(env.dek_nonce, env.wrapped_dek, b"dek|" + aad)
        return AESGCM(dek).decrypt(env.nonce, env.ciphertext, aad)
    except Exception as e:  # InvalidTag: wrong key, wrong AAD or tampered data
        raise EnvelopeError("cannot decrypt: wrong key, wrong binding or tampered data") from e


def secret_aad(workspace_id: str, secret_id: str, kind: str) -> bytes:
    return f"{workspace_id}|{secret_id}|{kind}".encode()
