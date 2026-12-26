"""Adapters from the persisted signing-key store to first-party OAuth primitives.

The database stores encrypted private material and public JWKs. This module
loads private bytes only for the active signer and exposes public-only records
for JWKS publication. It does not register routes, activate keys, or read
secrets from process environment itself.
"""
from __future__ import annotations

from collections.abc import Iterable

from mcp_oauth_server.signing import (
    PublicSigningKey,
    SigningConfigurationError,
    SigningKey,
)


def load_active_signing_key_from_store(*, key_id: str) -> SigningKey:
    """Load exactly the requested active key through the versioned keyring service."""
    if not isinstance(key_id, str) or not key_id.strip():
        raise SigningConfigurationError("An active persisted signing key ID is required.")
    try:
        from mcp_signing_keys.services import load_active_private_key

        private_key = load_active_private_key(key_id=key_id)
        return SigningKey(key_id=key_id, private_key=private_key)
    except SigningConfigurationError:
        raise
    except Exception as exc:
        # Keep DB, keyring and cryptographic details out of issuer-facing errors.
        raise SigningConfigurationError("The active persisted signing key is unavailable.") from exc


def load_published_public_signing_keys_from_store() -> tuple[PublicSigningKey, ...]:
    """Return only active and unexpired verify-only public JWKs from PostgreSQL."""
    try:
        from mcp_signing_keys.services import get_published_public_jwks

        document = get_published_public_jwks()
        raw_keys = document.get("keys") if isinstance(document, dict) else None
        if not isinstance(raw_keys, list):
            raise SigningConfigurationError("The persisted public JWKS projection is invalid.")
        keys = tuple(
            PublicSigningKey(key_id=item.get("kid"), public_jwk=item)
            for item in raw_keys
            if isinstance(item, dict)
        )
        if len(keys) != len(raw_keys):
            raise SigningConfigurationError("The persisted public JWKS projection is invalid.")
        if len({key.key_id for key in keys}) != len(keys):
            raise SigningConfigurationError("Persisted public signing key IDs are not unique.")
        return keys
    except SigningConfigurationError:
        raise
    except Exception as exc:
        raise SigningConfigurationError("The persisted public signing keys are unavailable.") from exc
