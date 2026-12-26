"""Standards-shaped public metadata documents for the isolated first-party issuer.

Endpoint URLs must share the exact HTTPS origin of the configured issuer. These
builders do not create HTTP views, register routes, or publish metadata.
"""
from __future__ import annotations

from collections.abc import Iterable
from urllib.parse import urlsplit

from mcp_oauth_server.config import IssuerConfig
from mcp_oauth_server.signing import PublicSigningKey, SigningKey, build_jwks


class MetadataConfigurationError(ValueError):
    """Raised when public OAuth metadata cannot be built safely."""


def _https_url(value: str, field: str):
    if not isinstance(value, str) or not value or value != value.strip():
        raise MetadataConfigurationError(f"{field} must be an absolute HTTPS URL.")
    parsed = urlsplit(value)
    if (parsed.scheme != "https" or not parsed.hostname or parsed.username is not None
            or parsed.password is not None or parsed.query or parsed.fragment):
        raise MetadataConfigurationError(f"{field} must be HTTPS without credentials, query, or fragment.")
    try:
        port = parsed.port
    except ValueError as exc:
        raise MetadataConfigurationError(f"{field} contains an invalid port.") from exc
    # Normalize the default HTTPS port so equivalent origins compare equally.
    host = parsed.hostname.lower()
    origin = (host, port or 443)
    return value, origin


def build_jwks_document(signing_keys: Iterable[SigningKey | PublicSigningKey]) -> dict[str, list[dict[str, str]]]:
    """Build the public JWKS document; private key parameters are never serialized."""
    return build_jwks(signing_keys)


def build_authorization_server_metadata(
    config: IssuerConfig, *, authorization_endpoint: str, token_endpoint: str, jwks_uri: str
) -> dict[str, object]:
    """Build minimal RFC 8414 metadata, constrained to the issuer's HTTPS origin."""
    if not isinstance(config, IssuerConfig):
        raise MetadataConfigurationError("A validated issuer configuration is required.")
    issuer, issuer_origin = _https_url(config.issuer, "issuer")
    endpoints = {}
    for field, value in (
        ("authorization_endpoint", authorization_endpoint),
        ("token_endpoint", token_endpoint),
        ("jwks_uri", jwks_uri),
    ):
        normalized, origin = _https_url(value, field)
        if origin != issuer_origin:
            raise MetadataConfigurationError(f"{field} must use the configured issuer HTTPS origin.")
        endpoints[field] = normalized
    return {
        "issuer": issuer,
        **endpoints,
        "response_types_supported": ["code"],
        "grant_types_supported": ["authorization_code"],
        "code_challenge_methods_supported": ["S256"],
    }
