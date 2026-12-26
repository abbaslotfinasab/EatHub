"""Strict RS256 signing and public JWKS primitives for the first-party issuer."""
from __future__ import annotations

import base64
import re
import time
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any

import jwt
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.rsa import RSAPrivateKey, RSAPublicNumbers

_ALLOWED_KID = re.compile(r"^[A-Za-z0-9._-]{1,128}$")
_B64URL_UINT = re.compile(r"^[A-Za-z0-9_-]+$")
_MIN_RSA_BITS = 2048
_REQUIRED_ACCESS_TOKEN_CLAIMS = ("iss", "sub", "aud", "exp", "iat", "jti", "client_id", "scope")


class SigningConfigurationError(ValueError):
    """Raised when issuer signing material or token claims are unsafe."""


def _base64url_uint(value: int) -> str:
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise SigningConfigurationError("RSA public-key parameters must be positive integers.")
    length = (value.bit_length() + 7) // 8
    return base64.urlsafe_b64encode(value.to_bytes(length, "big")).rstrip(b"=").decode("ascii")


def _decode_base64url_uint(value: Any) -> int:
    if not isinstance(value, str) or not _B64URL_UINT.fullmatch(value):
        raise SigningConfigurationError("RSA public-key parameters must be canonical base64url integers.")
    try:
        raw = base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))
    except (ValueError, TypeError) as exc:
        raise SigningConfigurationError("RSA public-key parameters are malformed.") from exc
    number = int.from_bytes(raw, "big")
    if number <= 0 or _base64url_uint(number) != value:
        raise SigningConfigurationError("RSA public-key parameters are not canonical.")
    return number


def _validate_public_jwk(*, key_id: str, public_jwk: Mapping[str, Any]) -> dict[str, str]:
    if not isinstance(key_id, str) or not _ALLOWED_KID.fullmatch(key_id):
        raise SigningConfigurationError("A valid public signing key ID is required.")
    if not isinstance(public_jwk, Mapping) or set(public_jwk) != {"kty", "use", "alg", "kid", "n", "e"}:
        raise SigningConfigurationError("A public-only RSA JWK with the exact supported members is required.")
    if (public_jwk.get("kty"), public_jwk.get("use"), public_jwk.get("alg"), public_jwk.get("kid")) != (
        "RSA", "sig", "RS256", key_id
    ):
        raise SigningConfigurationError("Public JWK metadata does not match the signing key.")
    try:
        public_key = RSAPublicNumbers(
            _decode_base64url_uint(public_jwk["e"]),
            _decode_base64url_uint(public_jwk["n"]),
        ).public_key()
    except (ValueError, TypeError) as exc:
        raise SigningConfigurationError("The public RSA JWK is invalid.") from exc
    if public_key.key_size < _MIN_RSA_BITS:
        raise SigningConfigurationError("RSA signing keys must be at least 2048 bits.")
    return {name: str(public_jwk[name]) for name in ("kty", "use", "alg", "kid", "n", "e")}


@dataclass(frozen=True, slots=True)
class SigningKey:
    """An active private signing key and its safe public JWK representation."""
    key_id: str
    private_key: RSAPrivateKey

    @property
    def public_jwk(self) -> dict[str, str]:
        numbers = self.private_key.public_key().public_numbers()
        return {
            "kty": "RSA", "use": "sig", "alg": "RS256", "kid": self.key_id,
            "n": _base64url_uint(numbers.n), "e": _base64url_uint(numbers.e),
        }


@dataclass(frozen=True, slots=True)
class PublicSigningKey:
    """A validated public-only key suitable for JWKS publication, never signing."""
    key_id: str
    public_jwk: Mapping[str, Any]

    def __post_init__(self) -> None:
        validated = _validate_public_jwk(key_id=self.key_id, public_jwk=self.public_jwk)
        object.__setattr__(self, "public_jwk", validated)


def load_active_signing_key(*, private_key_pem: str | bytes, key_id: str, algorithm: str = "RS256") -> SigningKey:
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


def validate_access_token_claims(
    claims: Mapping[str, Any], *, issuer: str, resource_audience: str,
    max_lifetime_seconds: int, now: int | None = None,
) -> dict[str, Any]:
    """Validate the required EatHub RFC 9068 claim contract before signing."""
    if not isinstance(claims, Mapping):
        raise SigningConfigurationError("Access-token claims must be a mapping.")
    missing = [name for name in _REQUIRED_ACCESS_TOKEN_CLAIMS if name not in claims]
    if missing:
        raise SigningConfigurationError("Missing required access-token claims: " + ", ".join(missing))
    for name in ("iss", "sub", "jti", "client_id", "scope"):
        value = claims[name]
        if not isinstance(value, str) or not value.strip():
            raise SigningConfigurationError(f"Access-token claim {name} must be a non-empty string.")
    if claims["iss"] != issuer:
        raise SigningConfigurationError("Access-token issuer does not match the configured issuer.")
    audience = claims["aud"]
    if isinstance(audience, str):
        audiences = [audience]
    elif isinstance(audience, (list, tuple)) and audience and all(isinstance(item, str) and item for item in audience):
        audiences = list(audience)
    else:
        raise SigningConfigurationError("Access-token audience must be a string or non-empty string list.")
    # EatHub access tokens are resource-bound: accepting additional audiences
    # would let the same bearer token cross resource-server trust boundaries.
    if audiences != [resource_audience]:
        raise SigningConfigurationError("Access-token audience must exactly match the configured resource.")
    for name in ("iat", "exp"):
        if isinstance(claims[name], bool) or not isinstance(claims[name], int):
            raise SigningConfigurationError(f"Access-token claim {name} must be an integer NumericDate.")
    if isinstance(max_lifetime_seconds, bool) or not isinstance(max_lifetime_seconds, int) or not 1 <= max_lifetime_seconds <= 900:
        raise SigningConfigurationError("Maximum access-token lifetime must be an integer from 1 to 900 seconds.")
    issued_at, expires_at = claims["iat"], claims["exp"]
    current_time = int(time.time()) if now is None else now
    if issued_at > current_time + 60:
        raise SigningConfigurationError("Access-token issued-at time is too far in the future.")
    if expires_at <= current_time or expires_at <= issued_at:
        raise SigningConfigurationError("Access-token expiration must be in the future and after issued-at.")
    if expires_at - issued_at > max_lifetime_seconds:
        raise SigningConfigurationError("Access-token lifetime exceeds the configured maximum.")
    if "nbf" in claims and (
        isinstance(claims["nbf"], bool) or not isinstance(claims["nbf"], int)
        or claims["nbf"] > expires_at or claims["nbf"] > current_time + 60
    ):
        raise SigningConfigurationError("Access-token not-before claim is invalid.")
    return dict(claims)


def sign_access_token(
    claims: Mapping[str, Any], signing_key: SigningKey, *, issuer: str,
    resource_audience: str, max_lifetime_seconds: int, now: int | None = None,
) -> str:
    """Sign only claims that satisfy the configured EatHub access-token contract."""
    if not isinstance(signing_key, SigningKey):
        raise SigningConfigurationError("A validated EatHub signing key is required.")
    validated_claims = validate_access_token_claims(
        claims, issuer=issuer, resource_audience=resource_audience,
        max_lifetime_seconds=max_lifetime_seconds, now=now,
    )
    try:
        return jwt.encode(
            validated_claims, signing_key.private_key, algorithm="RS256",
            headers={"typ": "at+jwt", "kid": signing_key.key_id},
        )
    except (jwt.PyJWTError, TypeError, ValueError) as exc:
        raise SigningConfigurationError("The access token could not be signed.") from exc


def build_jwks(signing_keys: Iterable[SigningKey | PublicSigningKey]) -> dict[str, list[dict[str, str]]]:
    """Return a public-only JWKS from private or public-only key projections."""
    keys = list(signing_keys)
    if not keys or any(not isinstance(key, (SigningKey, PublicSigningKey)) for key in keys):
        raise SigningConfigurationError("At least one validated signing key is required.")
    key_ids = [key.key_id for key in keys]
    if len(set(key_ids)) != len(key_ids):
        raise SigningConfigurationError("JWKS key IDs must be unique.")
    return {"keys": [_validate_public_jwk(key_id=key.key_id, public_jwk=key.public_jwk) for key in keys]}
