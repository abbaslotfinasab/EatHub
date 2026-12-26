"""Explicit, fail-closed configuration loading for the first-party issuer.

This module does not read process environment variables or Django settings.
The application composition root must pass a trusted settings mapping.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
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


def _validated_issuer_values(settings_values: Mapping[str, Any]) -> tuple[str, str, int]:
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
    return issuer, audience, lifetime


def load_issuer_config(settings_values: Mapping[str, Any]) -> IssuerConfig:
    """Build isolated issuer configuration from explicit PEM test/spike settings."""
    issuer, audience, lifetime = _validated_issuer_values(settings_values)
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


def load_persisted_issuer_config(
    settings_values: Mapping[str, Any],
    *,
    key_loader: Callable[..., SigningKey] | None = None,
) -> IssuerConfig:
    """Build issuer config using only the active PostgreSQL key.

    The caller supplies trusted, already-resolved settings. Private key PEM is
    never accepted here; the default adapter decrypts the exact active key
    using the configured runtime root-key keyring and fails closed otherwise.
    key_loader is a trusted dependency seam for composition and tests; it does
    not change the default persisted-store behavior.
    """
    issuer, audience, lifetime = _validated_issuer_values(settings_values)
    key_id = settings_values.get("MCP_OAUTH_SIGNING_KEY_ID")
    if not isinstance(key_id, str) or not key_id.strip() or key_id != key_id.strip():
        raise IssuerConfigurationError("MCP_OAUTH_SIGNING_KEY_ID must identify an active persisted key.")
    if key_loader is None:
        from mcp_oauth_server.persisted_keys import load_active_signing_key_from_store

        key_loader = load_active_signing_key_from_store
    if not callable(key_loader):
        raise IssuerConfigurationError("A trusted persisted signing-key loader is required.")
    try:
        key = key_loader(key_id=key_id)
    except Exception as exc:
        raise IssuerConfigurationError("The configured active persisted OAuth signing key is unavailable.") from exc
    if not isinstance(key, SigningKey) or key.key_id != key_id:
        raise IssuerConfigurationError("The persisted OAuth signing-key adapter returned an unexpected key.")
    return IssuerConfig(
        issuer=issuer,
        resource_audience=audience,
        signing_key=key,
        access_token_lifetime_seconds=lifetime,
    )
