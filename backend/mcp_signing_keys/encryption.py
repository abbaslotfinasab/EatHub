"""AES-256-GCM envelope encryption for persisted signing-key material.

The 32-byte root key is injected at runtime; it is never stored in PostgreSQL
or source control. The ciphertext envelope is versioned independently from
root-key rotation metadata.
"""
from __future__ import annotations

import base64
import os

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from django.conf import settings
from django.core.exceptions import ImproperlyConfigured

_PREFIX = "v1:"
_NONCE_BYTES = 12
_ENCRYPTION_VERSION = 1


class SigningKeyEncryptionError(ValueError):
    pass


def _root_key() -> bytes:
    encoded = getattr(settings, "MCP_SIGNING_KEYS_ROOT_KEY", "") or os.environ.get("MCP_SIGNING_KEYS_ROOT_KEY", "")
    if not isinstance(encoded, str) or not encoded:
        raise ImproperlyConfigured("MCP signing-key runtime root key is not configured.")
    try:
        key = base64.b64decode(encoded, validate=True)
    except (ValueError, TypeError) as exc:
        raise ImproperlyConfigured("MCP signing-key root key must be valid base64.") from exc
    if len(key) != 32:
        raise ImproperlyConfigured("MCP signing-key root key must decode to exactly 32 bytes.")
    return key


def _aad(*, key_id: str, algorithm: str, version: int) -> bytes:
    if not key_id or algorithm != "RS256" or version != _ENCRYPTION_VERSION:
        raise SigningKeyEncryptionError("Unsupported signing-key encryption metadata.")
    return f"eathub:mcp-signing-key:{version}:{algorithm}:{key_id}".encode("utf-8")


def encrypt_private_key(*, private_key_pem: str | bytes, key_id: str, algorithm: str = "RS256") -> tuple[str, int]:
    if not isinstance(private_key_pem, (str, bytes)) or not private_key_pem:
        raise SigningKeyEncryptionError("A non-empty PEM private key is required.")
    plaintext = private_key_pem.encode("utf-8") if isinstance(private_key_pem, str) else private_key_pem
    nonce = os.urandom(_NONCE_BYTES)
    ciphertext = AESGCM(_root_key()).encrypt(nonce, plaintext, _aad(key_id=key_id, algorithm=algorithm, version=_ENCRYPTION_VERSION))
    envelope = _PREFIX + base64.urlsafe_b64encode(nonce + ciphertext).rstrip(b"=").decode("ascii")
    return envelope, _ENCRYPTION_VERSION


def decrypt_private_key(*, encrypted_private_key: str, key_id: str, algorithm: str = "RS256", version: int = _ENCRYPTION_VERSION) -> bytes:
    if not isinstance(encrypted_private_key, str) or not encrypted_private_key.startswith(_PREFIX) or version != _ENCRYPTION_VERSION:
        raise SigningKeyEncryptionError("Unsupported or malformed signing-key ciphertext envelope.")
    encoded = encrypted_private_key[len(_PREFIX):]
    try:
        raw = base64.urlsafe_b64decode(encoded + "=" * (-len(encoded) % 4))
        if base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii") != encoded or len(raw) <= _NONCE_BYTES + 16:
            raise ValueError("Malformed ciphertext envelope.")
        return AESGCM(_root_key()).decrypt(raw[:_NONCE_BYTES], raw[_NONCE_BYTES:], _aad(key_id=key_id, algorithm=algorithm, version=version))
    except ImproperlyConfigured:
        raise
    except Exception as exc:
        raise SigningKeyEncryptionError("Signing-key ciphertext authentication failed.") from exc
