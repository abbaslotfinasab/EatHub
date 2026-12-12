"""Explicit, fail-closed configuration loading for the first-party issuer.

This module does not read process environment variables or Django settings.
The application composition root must pass a trusted settings mapping.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from urllib.parse import urlsplit
from typing import Any

from mcp_oauth_server.signing import SigningKey, load_active_signing_key


class IssuerConfigurationError(ValueError):
    """Raised when first-party issuer configuration is incomplete or unsafe."""


def _https_origin_or_resource(value: Any, setting_name: str) -> str:
    if not isinstance(value, str) or not value or value != value.strip():
        raise IssuerConfigurationError(f"{setting_name} must be a non-empty HTTPS URL.")
    parsed = urlsplit(value)
    if (
        parsed.scheme != "https"
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
        or parsed.query
        or parsed.fragment
    ):
        raise IssuerConfigurationError(f"{setting_name} must be an absolute HTTPS URL without credentials, query, or fragment.")
    try:
        parsed.port
    except ValueError as exc:
        raise IssuerConfigurationError(f"{setting_name} contains an invalid port.") from exc
    return value.rstrip("/")


@dataclass(frozen=True, slots=True)
class IssuerConfig:
    """Validated immutable configuration required by the issuer composition root."""

    issuer: str
    resource_audience: str
    signing_key: SigningKey
    access_token_lifetime_seconds: int


def load_issuer_config(settings_values: Mapping[str, Any]) -> IssuerConfig:
    """Build issuer configuration from explicit trusted settings; never use defaults."""
    if not isinstance(settings_values, Mapping):
        raise IssuerConfigurationError("Issuer settings must be supplied as a mapping.")

    issuer = _https_origin_or_resource(settings_values.get("MCP_OAUTH_ISSUER"), "MCP_OAUTH_ISSUER")
    audience = _https_origin_or_resource(
        settings_values.get("MCP_OAUTH_RESOURCE_AUDIENCE"),
        "MCP_OAUTH_RESOURCE_AUDIENCE",
    )
    lifetime = settings_values.get("MCP_OAUTH_ACCESS_TOKEN_TTL_SECONDS")
    if isinstance(lifetime, bool) or not isinstance(lifetime, int) or not 1 <= lifetime <= 900:
        raise IssuerConfigurationError("MCP_OAUTH_ACCESS_TOKEN_TTL_SECONDS must be an integer from 1 to 900.")

    try:
        key = load_active_signing_key(
            private_key_pem=settings_values.get("MCP_OAUTH_SIGNING_PRIVATE_KEY"),
            key_id=settings_values.get("MCP_OAUTH_SIGNING_KEY_ID"),
            algorithm=settings_values.get("MCP_OAUTH_SIGNING_ALGORITHM", "RS256"),
        )
    except (TypeError, ValueError) as exc:
        raise IssuerConfigurationError("First-party OAuth signing key configuration is invalid.") from exc

    return IssuerConfig(
        issuer=issuer,
        resource_audience=audience,
        signing_key=key,
        access_token_lifetime_seconds=lifetime,
    )
