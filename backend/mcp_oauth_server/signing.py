"""Strict RS256 signing and public JWKS primitives for the first-party issuer.

No network, environment, Django settings, or route access happens at import time.
Production wiring must supply key material explicitly and remain feature-gated.
"""

from __future__ import annotations

import base64
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any

import jwt
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.rsa import RSAPrivateKey


_ALLOWED_KID = re.compile(r"^[A-Za-z0-9._-]{1,128}$")
_MIN_RSA_BITS = 2048


class SigningConfigurationError(ValueError):
    """Raised when issuer signing material is missing or unsafe."""


def _base64url_uint(value: int) -> str:
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise SigningConfigurationError("RSA public-key parameters must be positive integers.")
    length = (value.bit_length() + 7) // 8
    encoded = base64.urlsafe_b64encode(value.to_bytes(length, "big"))
    return encoded.rstrip(b"=").decode("ascii")


@dataclass(frozen=True, slots=True)
class SigningKey:
    """An active private signing key and its safe public JWK representation."""

    key_id: str
    private_key: RSAPrivateKey

    @property
    def public_jwk(self) -> dict[str, str]:
        numbers = self.private_key.public_key().public_numbers()
        return {
            "kty": "RSA",
            "use": "sig",
            "alg": "RS256",
            "kid": self.key_id,
            "n": _base64url_uint(numbers.n),
            "e": _base64url_uint(numbers.e),
        }


def load_active_signing_key(
    *, private_key_pem: str | bytes, key_id: str, algorithm: str = "RS256"
) -> SigningKey:
    """Parse and validate an unencrypted RSA private key for RS256 signing."""
    if algorithm != "RS256":
        raise SigningConfigurationError("Only RS256 signing is supported.")
    if not isinstance(key_id, str) or not _ALLOWED_KID.fullmatch(key_id):
        raise SigningConfigurationError("A valid non-empty signing key ID is required.")
    if not isinstance(private_key_pem, (str, bytes)) or not private_key_pem:
        raise SigningConfigurationError("A PEM-encoded RSA private key is required.")

    pem_bytes = private_key_pem.encode("utf-8") if isinstance(private_key_pem, str) else private_key_pem
    try:
        key = serialization.load_pem_private_key(pem_bytes, password=None)
    except (TypeError, ValueError) as exc:
        raise SigningConfigurationError("The configured PEM private key is invalid or encrypted.") from exc

    if not isinstance(key, RSAPrivateKey):
        raise SigningConfigurationError("The configured signing key must be RSA.")
    if key.key_size < _MIN_RSA_BITS:
        raise SigningConfigurationError("RSA signing keys must be at least 2048 bits.")
    return SigningKey(key_id=key_id, private_key=key)


def sign_access_token(claims: Mapping[str, Any], signing_key: SigningKey) -> str:
    """Sign an RFC 9068-style access token with fixed algorithm and protected headers."""
    if not isinstance(signing_key, SigningKey):
        raise SigningConfigurationError("A validated EatHub signing key is required.")
    if not isinstance(claims, Mapping) or not claims:
        raise SigningConfigurationError("A non-empty access-token claims mapping is required.")
    try:
        return jwt.encode(
            dict(claims),
            signing_key.private_key,
            algorithm="RS256",
            headers={"typ": "at+jwt", "kid": signing_key.key_id},
        )
    except (jwt.PyJWTError, TypeError, ValueError) as exc:
        raise SigningConfigurationError("The access token could not be signed.") from exc


def build_jwks(signing_keys: Iterable[SigningKey]) -> dict[str, list[dict[str, str]]]:
    """Return a public-only JWKS; reject duplicate key IDs and invalid entries."""
    keys = list(signing_keys)
    if not keys or any(not isinstance(key, SigningKey) for key in keys):
        raise SigningConfigurationError("At least one validated signing key is required.")
    key_ids = [key.key_id for key in keys]
    if len(set(key_ids)) != len(key_ids):
        raise SigningConfigurationError("JWKS key IDs must be unique.")
    return {"keys": [key.public_jwk for key in keys]}
