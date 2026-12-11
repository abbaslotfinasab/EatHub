"""Fail-closed configuration for the future production MCP endpoint.

This module deliberately does not mount routes or issue credentials. It makes
operational prerequisites explicit so an incomplete deployment cannot expose
an unauthenticated MCP server.
"""
from __future__ import annotations

import os
from dataclasses import dataclass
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


def _https_origin(value: str, setting_name: str) -> str:
    parsed = urlparse(value)
    if parsed.scheme != "https" or not parsed.netloc or parsed.username or parsed.password:
        raise ImproperlyConfigured(f"{setting_name} must be an absolute HTTPS URL without credentials.")
    if parsed.query or parsed.fragment:
        raise ImproperlyConfigured(f"{setting_name} must not contain a query or fragment.")
    return value.rstrip("/")


def load_mcp_runtime_config(environ=None) -> McpRuntimeConfig:
    """Load production prerequisites; disabled mode needs no secrets or endpoints."""
    env = os.environ if environ is None else environ
    enabled = env.get("EATHUB_MCP_ENABLED", "false").strip().lower() in {"1", "true", "yes", "on"}
    path = env.get("EATHUB_MCP_PATH", "/mcp/v1").strip()
    if not path.startswith("/") or path == "/" or "?" in path or "#" in path:
        raise ImproperlyConfigured("EATHUB_MCP_PATH must be a non-root absolute path.")
    path = "/" + path.strip("/")
    if not enabled:
        return McpRuntimeConfig(False, path, "", "", frozenset(), "", "")

    issuer = _https_origin(env.get("EATHUB_MCP_OAUTH_ISSUER", ""), "EATHUB_MCP_OAUTH_ISSUER")
    audience = _https_origin(env.get("EATHUB_MCP_RESOURCE_AUDIENCE", ""), "EATHUB_MCP_RESOURCE_AUDIENCE")
    clients = frozenset(item.strip() for item in env.get("EATHUB_MCP_ALLOWED_CLIENT_IDS", "").split(",") if item.strip())
    if not clients:
        raise ImproperlyConfigured("EATHUB_MCP_ALLOWED_CLIENT_IDS must contain at least one registered client ID.")
    purpose = env.get("EATHUB_MCP_DISCLOSURE_PURPOSE", "").strip()
    if purpose != "customer_menu_browsing":
        raise ImproperlyConfigured("The initial MCP publication is restricted to customer_menu_browsing.")
    redis_url = env.get("CAPABILITY_RATE_LIMIT_REDIS_URL", "").strip()
    if not redis_url.startswith(("redis://", "rediss://")):
        raise ImproperlyConfigured("CAPABILITY_RATE_LIMIT_REDIS_URL must configure Redis for MCP rate limiting.")
    return McpRuntimeConfig(True, path, issuer, audience, clients, purpose, redis_url)
