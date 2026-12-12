"""Standards-shaped public metadata documents for the isolated first-party issuer.

These builders do not create HTTP views, register routes, or publish metadata.
The application must explicitly mount and feature-gate endpoints after review.
"""

from __future__ import annotations

from collections.abc import Iterable
from urllib.parse import urlsplit

from mcp_oauth_server.config import IssuerConfig
from mcp_oauth_server.signing import SigningKey, build_jwks


class MetadataConfigurationError(ValueError):
    """Raised when public OAuth metadata cannot be built safely."""


def _https_url(value: str, field: str) -> str:
    if not isinstance(value, str) or not value or value != value.strip():
        raise MetadataConfigurationError(f"{field} must be an absolute HTTPS URL.")
    parsed = urlsplit(value)
    if (
        parsed.scheme != "https"
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
        or parsed.query
        or parsed.fragment
    ):
        raise MetadataConfigurationError(f"{field} must be HTTPS without credentials, query, or fragment.")
    try:
        parsed.port
    except ValueError as exc:
        raise MetadataConfigurationError(f"{field} contains an invalid port.") from exc
    return value


def build_jwks_document(signing_keys: Iterable[SigningKey]) -> dict[str, list[dict[str, str]]]:
    """Build the public JWKS document; private key parameters are never serialized."""
    return build_jwks(signing_keys)


def build_authorization_server_metadata(
    config: IssuerConfig,
    *,
    authorization_endpoint: str,
    token_endpoint: str,
    jwks_uri: str,
) -> dict[str, object]:
    """Build minimal RFC 8414 metadata for the implemented authorization-code flow.

    Endpoint URLs are explicit inputs: this module does not assume or publish routes.
    Refresh-token, client-authentication, and other capabilities are intentionally
    omitted until their policies and implementations are reviewed.
    """
    if not isinstance(config, IssuerConfig):
        raise MetadataConfigurationError("A validated issuer configuration is required.")

    endpoints = {
        "authorization_endpoint": _https_url(authorization_endpoint, "authorization_endpoint"),
        "token_endpoint": _https_url(token_endpoint, "token_endpoint"),
        "jwks_uri": _https_url(jwks_uri, "jwks_uri"),
    }
    issuer = _https_url(config.issuer, "issuer")
    return {
        "issuer": issuer,
        **endpoints,
        "response_types_supported": ["code"],
        "grant_types_supported": ["authorization_code"],
        "code_challenge_methods_supported": ["S256"],
    }
