"""Operator passwords (argon2id) and TOTP."""

from __future__ import annotations

import secrets

import pyotp
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError

_hasher = PasswordHasher()  # argon2id with the library's current defaults

MIN_PASSWORD_LENGTH = 12


class WeakPassword(ValueError):
    pass


def check_strength(password: str) -> None:
    if len(password) < MIN_PASSWORD_LENGTH:
        raise WeakPassword(f"password must be at least {MIN_PASSWORD_LENGTH} characters")
    if len(set(password)) < 6:
        raise WeakPassword("password has too few distinct characters")


def hash_password(password: str) -> str:
    check_strength(password)
    return _hasher.hash(password)


# A hash of a random string, so a login for an unknown email spends the same time.
_DUMMY_HASH = _hasher.hash(secrets.token_urlsafe(16))


def verify_password(stored_hash: str | None, password: str) -> bool:
    try:
        return _hasher.verify(stored_hash or _DUMMY_HASH, password) and stored_hash is not None
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return False


def needs_rehash(stored_hash: str) -> bool:
    return _hasher.check_needs_rehash(stored_hash)


def new_totp_seed() -> str:
    return pyotp.random_base32()


def totp_uri(seed: str, email: str, issuer: str = "ProfileHub") -> str:
    return pyotp.TOTP(seed).provisioning_uri(name=email, issuer_name=issuer)


def verify_totp(seed: str, code: str) -> bool:
    code = (code or "").strip().replace(" ", "")
    if not code.isdigit() or len(code) != 6:
        return False
    return pyotp.TOTP(seed).verify(code, valid_window=1)
