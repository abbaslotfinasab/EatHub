"""Authenticated encryption for persisted OAuth signing-key material.

The root key is injected at runtime and is never stored in PostgreSQL or source control.
"""
from __future__ import annotations

import base64
import os

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from django.conf import settings
from django.core.exceptions import ImproperlyConfigured

_ENVELOPE_PREFIX = "v1:"
_KEY_VERSION = 1
_NONCE_BYTES = 12


class SigningKeyEncryptionError(ValueError):
    """Raised when signing-key ciphertext cannot be safely handled."""


def _root_key() -> bytes:
    encoded = getattr(settings, "MCP_OAUTH_SIGNING_ENCRYPTION_KEY", "") or os.environ.get(
        "MCP_OAUTH_SIGNING_ENCRYPTION_KEY", ""
    )
    if not isinstance(encoded, str) or not encoded:
        raise ImproperlyConfigured("OAuth signing-key encryption root key is not configured.")
    try:
        key = base64.b64decode(encoded, validate=True)
    except (ValueError, TypeError) as exc:
        raise ImproperlyConfigured("OAuth signing-key encryption root key must be base64.") from exc
    if len(key) != 32:
        raise ImproperlyConfigured("OAuth signing-key encryption root key must decode to exactly 32 bytes.")
    return key


def _aad(*, key_id: str, algorithm: str, version: int) -> bytes:
    if not key_id or algorithm != "RS256" or version != _KEY_VERSION:
        raise SigningKeyEncryptionError("Unsupported signing-key encryption metadata.")
    return f"eathub:mcp-oauth-signing-key:{version}:{algorithm}:{key_id}".encode("utf-8")


def encrypt_private_key(*, private_key_pem: str | bytes, key_id: str, algorithm: str = "RS256") -> tuple[str, int]:
    if not isinstance(private_key_pem, (str, bytes)) or not private_key_pem:
        raise SigningKeyEncryptionError("A non-empty PEM private key is required.")
    plaintext = private_key_pem.encode("utf-8") if isinstance(private_key_pem, str) else private_key_pem
    nonce = os.urandom(_NONCE_BYTES)
    version = _KEY_VERSION
    ciphertext = AESGCM(_root_key()).encrypt(
        nonce, plaintext, _aad(key_id=key_id, algorithm=algorithm, version=version)
    )
    envelope = _ENVELOPE_PREFIX + base64.urlsafe_b64encode(nonce + ciphertext).rstrip(b"=").decode("ascii")
    return envelope, version


def decrypt_private_key(*, encrypted_private_key: str, key_id: str, algorithm: str = "RS256", version: int = _KEY_VERSION) -> bytes:
    if not isinstance(encrypted_private_key, str) or not encrypted_private_key.startswith(_ENVELOPE_PREFIX):
        raise SigningKeyEncryptionError("Unsupported or malformed signing-key ciphertext envelope.")
    if version != _KEY_VERSION:
        raise SigningKeyEncryptionError("Unsupported signing-key encryption version.")
    encoded = encrypted_private_key[len(_ENVELOPE_PREFIX):]
    try:
        raw = base64.urlsafe_b64decode(encoded + "=" * (-len(encoded) % 4))
        canonical = base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")
        if canonical != encoded:
            raise ValueError("non-canonical base64url envelope")
        if len(raw) <= _NONCE_BYTES + 16:
            raise ValueError("ciphertext too short")
        plaintext = AESGCM(_root_key()).decrypt(
            raw[:_NONCE_BYTES], raw[_NONCE_BYTES:],
            _aad(key_id=key_id, algorithm=algorithm, version=version),
        )
        return plaintext
    except ImproperlyConfigured:
        raise
    except Exception as exc:
        raise SigningKeyEncryptionError("Signing-key ciphertext authentication failed.") from exc
