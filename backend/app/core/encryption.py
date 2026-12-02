"""Symmetric encryption helpers for storing workflow secrets at rest.

Uses Fernet (AES-128-CBC + HMAC-SHA256) with a key derived from SECRET_KEY.
The same SECRET_KEY that signs JWTs is used — changing it invalidates all
stored secrets, so treat key rotation as a migration event.
"""
from __future__ import annotations

import base64
import hashlib

from cryptography.fernet import Fernet, InvalidToken

from app.core.config import settings


def _fernet() -> Fernet:
    raw = settings.SECRET_KEY.encode("utf-8")
    # SHA-256 gives exactly 32 bytes; Fernet needs URL-safe base64 of 32 bytes
    key = base64.urlsafe_b64encode(hashlib.sha256(raw).digest())
    return Fernet(key)


def encrypt_secret(plaintext: str) -> str:
    """Return a Fernet-encrypted, base64-encoded ciphertext string."""
    return _fernet().encrypt(plaintext.encode("utf-8")).decode("ascii")


def decrypt_secret(ciphertext: str) -> str:
    """Decrypt a value produced by encrypt_secret(). Raises ValueError on bad input."""
    try:
        return _fernet().decrypt(ciphertext.encode("ascii")).decode("utf-8")
    except (InvalidToken, Exception) as exc:
        raise ValueError(f"Failed to decrypt secret: {exc}") from exc
