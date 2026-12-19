"""Authenticated encryption and PostgreSQL coordination for OAuth signing keys.

The versioned root-key ring is injected at runtime. Key bytes are never stored
in PostgreSQL, emitted in errors, or included in audit records.
"""
from __future__ import annotations

import base64
import os

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from django.conf import settings
from django.core.exceptions import ImproperlyConfigured
from django.db import connection

_FORMAT_VERSION = 2
_ENVELOPE_PREFIXES = {1: "v1:", 2: "v2:"}
_NONCE_BYTES = 12
_LOCK_NAMESPACE = 0x45415448
_LOCK_RESOURCE = 0x4D43504F


class SigningKeyEncryptionError(ValueError):
    """Raised when signing-key ciphertext or root-key configuration is invalid."""


def _decode_root_key(encoded: object) -> bytes:
    if not isinstance(encoded, str) or not encoded:
        raise ImproperlyConfigured("OAuth signing-key root key is not configured.")
    try:
        key = base64.b64decode(encoded, validate=True)
    except (ValueError, TypeError) as exc:
        raise ImproperlyConfigured("OAuth signing-key root key must be valid base64.") from exc
    if len(key) != 32:
        raise ImproperlyConfigured("OAuth signing-key root key must decode to exactly 32 bytes.")
    return key


def _configured_keyring() -> dict[int, bytes]:
    configured = getattr(settings, "MCP_OAUTH_SIGNING_ENCRYPTION_KEYS", None)
    if configured is None:
        # Backwards-compatible v1 only. Once a keyring is explicitly supplied,
        # never silently supplement it from the legacy single-key setting.
        legacy = getattr(settings, "MCP_OAUTH_SIGNING_ENCRYPTION_KEY", "") or os.environ.get(
            "MCP_OAUTH_SIGNING_ENCRYPTION_KEY", ""
        )
        return {1: _decode_root_key(legacy)}
    if not isinstance(configured, dict) or not configured:
        raise ImproperlyConfigured("OAuth signing-key root keyring must be a non-empty version map.")
    result: dict[int, bytes] = {}
    for raw_version, encoded in configured.items():
        if isinstance(raw_version, bool):
            raise ImproperlyConfigured("OAuth signing-key root key versions must be positive integers.")
        try:
            version = int(raw_version)
        except (TypeError, ValueError) as exc:
            raise ImproperlyConfigured("OAuth signing-key root key versions must be positive integers.") from exc
        if version < 1 or version > 32767 or str(version) != str(raw_version) or version in result:
            raise ImproperlyConfigured("OAuth signing-key root key versions must be unique positive integers.")
        result[version] = _decode_root_key(encoded)
    return result


def active_root_key_version() -> int:
    value = getattr(settings, "MCP_OAUTH_SIGNING_ENCRYPTION_ACTIVE_VERSION", 1)
    if isinstance(value, bool) or not isinstance(value, int) or value < 1 or value > 32767:
        raise ImproperlyConfigured("OAuth signing-key active root-key version must be a positive integer.")
    if value not in _configured_keyring():
        raise ImproperlyConfigured("The active OAuth signing-key root version is unavailable.")
    return value


def ensure_root_key_version_available(version: int) -> None:
    if isinstance(version, bool) or not isinstance(version, int) or version < 1 or version > 32767:
        raise ImproperlyConfigured("OAuth signing-key root-key version must be a positive integer.")
    if version not in _configured_keyring():
        raise ImproperlyConfigured("A required OAuth signing-key root version is unavailable.")


def _root_key(version: int) -> bytes:
    keyring = _configured_keyring()
    try:
        return keyring[version]
    except KeyError as exc:
        raise ImproperlyConfigured("A required OAuth signing-key root version is unavailable.") from exc


def _aad(*, key_id: str, algorithm: str, format_version: int, root_key_version: int) -> bytes:
    if (
        not isinstance(key_id, str) or not key_id
        or algorithm != "RS256"
        or isinstance(root_key_version, bool) or not isinstance(root_key_version, int)
        or root_key_version < 1
    ):
        raise SigningKeyEncryptionError("Unsupported signing-key encryption metadata.")
    if format_version == 1:
        # Backwards compatibility for ciphertext written by PR #446. Its AAD
        # did not carry a root-key version, so v1 is permanently pinned to root 1.
        if root_key_version != 1:
            raise SigningKeyEncryptionError("Legacy ciphertext format is valid only with root-key version 1.")
        return f"eathub:mcp-oauth-signing-key:1:{algorithm}:{key_id}".encode("utf-8")
    if format_version == 2:
        return (
            f"eathub:mcp-oauth-signing-key:format:{format_version}:root:{root_key_version}:"
            f"{algorithm}:{key_id}"
        ).encode("utf-8")
    raise SigningKeyEncryptionError("Unsupported signing-key ciphertext format version.")


def encrypt_private_key(
    *, private_key_pem: str | bytes, key_id: str, algorithm: str = "RS256",
    root_key_version: int | None = None,
) -> tuple[str, int]:
    if not isinstance(private_key_pem, (str, bytes)) or not private_key_pem:
        raise SigningKeyEncryptionError("A non-empty PEM private key is required.")
    selected_root_version = active_root_key_version() if root_key_version is None else root_key_version
    plaintext = private_key_pem.encode("utf-8") if isinstance(private_key_pem, str) else private_key_pem
    nonce = os.urandom(_NONCE_BYTES)
    ciphertext = AESGCM(_root_key(selected_root_version)).encrypt(
        nonce, plaintext,
        _aad(
            key_id=key_id, algorithm=algorithm, format_version=_FORMAT_VERSION,
            root_key_version=selected_root_version,
        ),
    )
    envelope = _ENVELOPE_PREFIXES[_FORMAT_VERSION] + base64.urlsafe_b64encode(nonce + ciphertext).rstrip(b"=").decode("ascii")
    return envelope, _FORMAT_VERSION


def decrypt_private_key(
    *, encrypted_private_key: str, key_id: str, algorithm: str = "RS256",
    version: int = 1, root_key_version: int = 1,
) -> bytes:
    if not isinstance(encrypted_private_key, str) or version not in _ENVELOPE_PREFIXES:
        raise SigningKeyEncryptionError("Unsupported or malformed signing-key ciphertext envelope.")
    prefix = _ENVELOPE_PREFIXES[version]
    if not encrypted_private_key.startswith(prefix):
        raise SigningKeyEncryptionError("Ciphertext envelope prefix does not match its format version.")
    try:
        raw_version = root_key_version
        key = _root_key(raw_version)
        encoded = encrypted_private_key[len(prefix):]
        raw = base64.urlsafe_b64decode(encoded + "=" * (-len(encoded) % 4))
        canonical = base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")
        if canonical != encoded or len(raw) <= _NONCE_BYTES + 16:
            raise ValueError("invalid ciphertext envelope")
        return AESGCM(key).decrypt(
            raw[:_NONCE_BYTES], raw[_NONCE_BYTES:],
            _aad(
                key_id=key_id, algorithm=algorithm, format_version=version,
                root_key_version=raw_version,
            ),
        )
    except ImproperlyConfigured:
        raise
    except Exception as exc:
        raise SigningKeyEncryptionError("Signing-key ciphertext authentication failed.") from exc


def acquire_signing_key_ring_shared_lock() -> None:
    """Serialize issuer/lifecycle work against exclusive root-key re-encryption."""
    if (
        connection.vendor == "sqlite"
        and getattr(settings, "MCP_OAUTH_ALLOW_SQLITE_SIGNING_KEY_LOCKS", False) is True
        and connection.in_atomic_block
    ):
        # Explicitly limited to the isolated compatibility-test settings module.
        return
    if connection.vendor != "postgresql" or not connection.in_atomic_block:
        raise ImproperlyConfigured("Managed OAuth signing-key operations require an atomic PostgreSQL transaction.")
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT pg_advisory_xact_lock_shared(%s, %s)",
            [_LOCK_NAMESPACE, _LOCK_RESOURCE],
        )


def acquire_signing_key_ring_exclusive_lock() -> None:
    """Block token issuance and all shared ring operations until transaction end."""
    if connection.vendor != "postgresql" or not connection.in_atomic_block:
        raise ImproperlyConfigured("OAuth signing-key root rotation requires an atomic PostgreSQL transaction.")
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT pg_advisory_xact_lock(%s, %s)",
            [_LOCK_NAMESPACE, _LOCK_RESOURCE],
        )
