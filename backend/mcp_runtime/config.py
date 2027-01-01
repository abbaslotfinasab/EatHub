"""Fail-closed configuration for the future production MCP endpoint.

This module deliberately does not mount routes or issue credentials. It makes
operational prerequisites explicit so an incomplete deployment cannot expose
an unauthenticated MCP server.
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass
from types import MappingProxyType
from typing import Mapping
from urllib.parse import urlparse

from django.core.exceptions import ImproperlyConfigured


@dataclass(frozen=True, slots=True)
class McpRuntimeConfig:
    enabled: bool
    path: str
    issuer: str
    audience: str
    allowed_client_ids: frozenset[str]
    disclosure_purpose: str
    rate_limit_redis_url: str
    guest_issuers: frozenset[str] = frozenset()
    allowed_client_ids_by_issuer: Mapping[str, frozenset[str]] | None = None


def _https_url(value: str, setting_name: str) -> str:
    """Validate an absolute HTTPS identifier without rewriting its exact value."""
    if not isinstance(value, str) or not value or value != value.strip():
        raise ImproperlyConfigured(f"{setting_name} must be an absolute HTTPS URL.")
    if any(character.isspace() or ord(character) < 32 or character == "\\" for character in value):
        raise ImproperlyConfigured(f"{setting_name} contains invalid URL characters.")
    try:
        parsed = urlparse(value)
        port = parsed.port
    except ValueError as exc:
        raise ImproperlyConfigured(f"{setting_name} contains an invalid port.") from exc
    if (
        parsed.scheme != "https"
        or not parsed.hostname
        or parsed.username
        or parsed.password
        or parsed.fragment
        or parsed.query
    ):
        raise ImproperlyConfigured(
            f"{setting_name} must be an absolute HTTPS URL without credentials, query, or fragment."
        )
    if port is not None and not 1 <= port <= 65535:
        raise ImproperlyConfigured(f"{setting_name} contains an invalid port.")
    return value


def _redis_url(value: str) -> str:
    if not isinstance(value, str) or not value or value != value.strip():
        raise ImproperlyConfigured("CAPABILITY_RATE_LIMIT_REDIS_URL must configure Redis.")
    try:
        parsed = urlparse(value)
        port = parsed.port
    except ValueError as exc:
        raise ImproperlyConfigured("CAPABILITY_RATE_LIMIT_REDIS_URL contains an invalid port.") from exc
    if (
        parsed.scheme not in {"redis", "rediss"}
        or not parsed.hostname
        or parsed.query
        or parsed.fragment
        or (port is not None and not 1 <= port <= 65535)
    ):
        raise ImproperlyConfigured(
            "CAPABILITY_RATE_LIMIT_REDIS_URL must be a valid redis:// or rediss:// URL."
        )
    return value


def _issuer_set(raw_value: str, setting_name: str) -> frozenset[str]:
    values = [item.strip() for item in raw_value.split(",") if item.strip()]
    if not values:
        raise ImproperlyConfigured(f"{setting_name} must contain at least one HTTPS issuer.")
    if len(values) != len(set(values)):
        raise ImproperlyConfigured(f"{setting_name} must not contain duplicate issuers.")
    return frozenset(_https_url(value, setting_name) for value in values)



def _issuer_client_map(raw_value: str, expected_issuers: frozenset[str]) -> Mapping[str, frozenset[str]]:
    """Parse an exact issuer -> client-ID map; no shared or fallback clients."""
    try:
        raw = json.loads(raw_value)
    except (TypeError, json.JSONDecodeError) as exc:
        raise ImproperlyConfigured(
            "EATHUB_MCP_ALLOWED_CLIENT_IDS_BY_ISSUER must be a JSON object keyed by exact issuer URL."
        ) from exc
    if not isinstance(raw, dict) or set(raw) != set(expected_issuers):
        raise ImproperlyConfigured(
            "EATHUB_MCP_ALLOWED_CLIENT_IDS_BY_ISSUER must classify every configured issuer exactly once."
        )
    parsed: dict[str, frozenset[str]] = {}
    for issuer, values in raw.items():
        if (
            not isinstance(values, list) or not values
            or any(not isinstance(value, str) or not value or value != value.strip() for value in values)
            or len(values) != len(set(values))
        ):
            raise ImproperlyConfigured(
                "Every issuer must have a non-empty list of unique, non-blank client IDs."
            )
        parsed[issuer] = frozenset(values)
    return MappingProxyType(parsed)


def load_mcp_runtime_config(environ=None) -> McpRuntimeConfig:
    """Load production prerequisites; disabled mode needs no secrets or endpoints."""
    env = os.environ if environ is None else environ
    enabled_value = env.get("EATHUB_MCP_ENABLED", "false").strip().lower()
    if enabled_value not in {"1", "true", "yes", "on", "0", "false", "no", "off"}:
        raise ImproperlyConfigured(
            "EATHUB_MCP_ENABLED must be an explicit boolean (true/false)."
        )
    enabled = enabled_value in {"1", "true", "yes", "on"}
    path = env.get("EATHUB_MCP_PATH", "/mcp/v1").strip()
    if (
        not path.startswith("/")
        or path == "/"
        or "?" in path
        or "#" in path
        or "//" in path
        or any(ord(character) < 32 for character in path)
    ):
        raise ImproperlyConfigured("EATHUB_MCP_PATH must be a non-root absolute path.")
    path = "/" + path.strip("/")
    if not enabled:
        return McpRuntimeConfig(False, path, "", "", frozenset(), "", "")

    issuer = _https_url(env.get("EATHUB_MCP_OAUTH_ISSUER", ""), "EATHUB_MCP_OAUTH_ISSUER")
    guest_issuers = _issuer_set(
        env.get("EATHUB_MCP_GUEST_OAUTH_ISSUERS", ""),
        "EATHUB_MCP_GUEST_OAUTH_ISSUERS",
    )
    if issuer in guest_issuers:
        raise ImproperlyConfigured("The member issuer cannot also be a guest issuer.")
    audience = _https_url(env.get("EATHUB_MCP_RESOURCE_AUDIENCE", ""), "EATHUB_MCP_RESOURCE_AUDIENCE")
    allowed_client_ids_by_issuer = _issuer_client_map(
        env.get("EATHUB_MCP_ALLOWED_CLIENT_IDS_BY_ISSUER", ""),
        frozenset({issuer}) | guest_issuers,
    )
    # Retain the union for legacy diagnostics only. Multi-issuer authentication
    # consumes the issuer-specific mapping and never this union.
    clients = frozenset().union(*allowed_client_ids_by_issuer.values())
    purpose = env.get("EATHUB_MCP_DISCLOSURE_PURPOSE", "customer_menu_browsing").strip()
    if purpose not in {
        "business_onboarding",
        "account_access_management",
        "restaurant_order_management",
        "customer_menu_browsing",
    }:
        raise ImproperlyConfigured("EATHUB_MCP_DISCLOSURE_PURPOSE is not a supported disclosure purpose.")
    redis_url = _redis_url(env.get("CAPABILITY_RATE_LIMIT_REDIS_URL", "").strip())
    return McpRuntimeConfig(
        True, path, issuer, audience, clients, purpose, redis_url, guest_issuers,
        allowed_client_ids_by_issuer,
    )
