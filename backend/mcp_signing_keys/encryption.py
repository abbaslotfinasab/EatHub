"""Versioned AES-256-GCM envelope encryption for persisted signing keys.

Root-key bytes are runtime-only. Envelope format version and root-key version
are independent: the ciphertext prefix identifies the former, while the
SigningKey row records the latter.
"""
from __future__ import annotations

import base64
import json
import os
import re

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from django.conf import settings
from django.core.exceptions import ImproperlyConfigured

_PREFIX = "v1:"
_NONCE_BYTES = 12
_ENVELOPE_VERSION = 1
_VERSION_LABEL = re.compile(r"^[1-9][0-9]*$")


class SigningKeyEncryptionError(ValueError):
    """Ciphertext or authenticated signing-key metadata is invalid."""


def _setting(name: str, env_name: str, default=None):
    value = getattr(settings, name, None)
    if value is not None:
        return value
    return os.environ.get(env_name, default)


def _unique_json_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate JSON object key.")
        result[key] = value
    return result


def _decode_root_key(encoded: str) -> bytes:
    if not isinstance(encoded, str) or not encoded:
        raise ImproperlyConfigured("MCP signing-key root key configuration is invalid.")
    try:
        key = base64.b64decode(encoded, validate=True)
    except (ValueError, TypeError) as exc:
        raise ImproperlyConfigured("MCP signing-key root key configuration is invalid.") from exc
    if len(key) != 32 or base64.b64encode(key).decode("ascii") != encoded:
        raise ImproperlyConfigured("MCP signing-key root key configuration is invalid.")
    return key


def _canonical_version(value) -> int:
    if not isinstance(value, str) or not _VERSION_LABEL.fullmatch(value):
        raise ImproperlyConfigured("MCP signing-key root-key version configuration is invalid.")
    version = int(value)
    if version > 32767:
        raise ImproperlyConfigured("MCP signing-key root-key version configuration is invalid.")
    return version


def _load_keyring() -> tuple[dict[int, bytes], int]:
    """Return validated runtime keys and the active write version.

    The legacy single-key setting is accepted only when no keyring was
    explicitly configured, and maps exclusively to root-key version 1.
    """
    raw_ring = _setting(
        "MCP_SIGNING_KEYS_ROOT_KEYRING_JSON",
        "MCP_SIGNING_KEYS_ROOT_KEYRING_JSON",
        "",
    )
    active_raw = _setting(
        "MCP_SIGNING_KEYS_ACTIVE_ROOT_KEY_VERSION",
        "MCP_SIGNING_KEYS_ACTIVE_ROOT_KEY_VERSION",
        "",
    )

    if raw_ring in (None, ""):
        legacy = _setting("MCP_SIGNING_KEYS_ROOT_KEY", "MCP_SIGNING_KEYS_ROOT_KEY", "")
        if not legacy:
            raise ImproperlyConfigured("MCP signing-key root key configuration is missing.")
        if active_raw not in ("", None, "1"):
            raise ImproperlyConfigured("Legacy MCP signing-key configuration supports version 1 only.")
        return {1: _decode_root_key(legacy)}, 1

    if not isinstance(raw_ring, str):
        raise ImproperlyConfigured("MCP signing-key root keyring must be a JSON object.")
    try:
        parsed = json.loads(raw_ring, object_pairs_hook=_unique_json_object)
    except (ValueError, TypeError) as exc:
        raise ImproperlyConfigured("MCP signing-key root keyring must be valid JSON without duplicate labels.") from exc
    if not isinstance(parsed, dict) or not parsed:
        raise ImproperlyConfigured("MCP signing-key root keyring must not be empty.")

    keys = {}
    for label, encoded in parsed.items():
        version = _canonical_version(label)
        if version in keys:
            raise ImproperlyConfigured("MCP signing-key root-key versions must be unique.")
        keys[version] = _decode_root_key(encoded)

    active_version = _canonical_version(active_raw)
    if active_version not in keys:
        raise ImproperlyConfigured("Active MCP signing-key root-key version is absent from the keyring.")
    return keys, active_version


def _root_key(version: int) -> bytes:
    keys, _ = _load_keyring()
    if isinstance(version, bool) or not isinstance(version, int) or version < 1:
        raise ImproperlyConfigured("Referenced MCP signing-key root-key version is invalid.")
    try:
        return keys[version]
    except KeyError as exc:
        raise ImproperlyConfigured("Referenced MCP signing-key root-key version is unavailable.") from exc


def _aad(*, key_id: str, algorithm: str, root_key_version: int) -> bytes:
    if (
        not isinstance(key_id, str)
        or not key_id
        or algorithm != "RS256"
        or isinstance(root_key_version, bool)
        or not isinstance(root_key_version, int)
        or root_key_version < 1
    ):
        raise SigningKeyEncryptionError("Unsupported signing-key encryption metadata.")
    return (
        f"eathub:mcp-signing-key:envelope-v{_ENVELOPE_VERSION}:"
        f"root-v{root_key_version}:{algorithm}:{key_id}"
    ).encode("utf-8")


def encrypt_private_key(
    *, private_key_pem: str | bytes, key_id: str, algorithm: str = "RS256"
) -> tuple[str, int]:
    if not isinstance(private_key_pem, (str, bytes)) or not private_key_pem:
        raise SigningKeyEncryptionError("A non-empty PEM private key is required.")
    _, active_version = _load_keyring()
    plaintext = private_key_pem.encode("utf-8") if isinstance(private_key_pem, str) else private_key_pem
    nonce = os.urandom(_NONCE_BYTES)
    ciphertext = AESGCM(_root_key(active_version)).encrypt(
        nonce,
        plaintext,
        _aad(key_id=key_id, algorithm=algorithm, root_key_version=active_version),
    )
    envelope = _PREFIX + base64.urlsafe_b64encode(nonce + ciphertext).rstrip(b"=").decode("ascii")
    return envelope, active_version


def decrypt_private_key(
    *,
    encrypted_private_key: str,
    key_id: str,
    algorithm: str = "RS256",
    version: int = 1,
) -> bytes:
    if not isinstance(encrypted_private_key, str) or not encrypted_private_key.startswith(_PREFIX):
        raise SigningKeyEncryptionError("Unsupported or malformed signing-key ciphertext envelope.")
    if isinstance(version, bool) or not isinstance(version, int) or version < 1:
        raise SigningKeyEncryptionError("Unsupported or malformed signing-key root-key version.")
    encoded = encrypted_private_key[len(_PREFIX):]
    try:
        raw = base64.urlsafe_b64decode(encoded + "=" * (-len(encoded) % 4))
        if base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii") != encoded or len(raw) <= _NONCE_BYTES + 16:
            raise ValueError("Malformed ciphertext envelope.")
        return AESGCM(_root_key(version)).decrypt(
            raw[:_NONCE_BYTES],
            raw[_NONCE_BYTES:],
            _aad(key_id=key_id, algorithm=algorithm, root_key_version=version),
        )
    except ImproperlyConfigured:
        raise
    except Exception as exc:
        raise SigningKeyEncryptionError("Signing-key ciphertext authentication failed.") from exc


def get_active_root_key_version() -> int:
    """Return the validated active write-key version without exposing key bytes."""
    _, active_version = _load_keyring()
    return active_version
