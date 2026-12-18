"""Fail-closed per-client OAuth scope policy for the isolated EatHub issuer."""
from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from django.conf import settings
from oauth2_provider.scopes import BaseScopes


class EatHubClientScopes(BaseScopes):
    """Expose only scopes explicitly provisioned for a registered OAuth client."""

    def _known_scopes(self) -> dict[str, str]:
        provider = getattr(settings, "OAUTH2_PROVIDER", {})
        scopes = provider.get("SCOPES", {}) if isinstance(provider, Mapping) else {}
        if not isinstance(scopes, Mapping):
            return {}
        return {
            name: description
            for name, description in scopes.items()
            if isinstance(name, str) and name and isinstance(description, str)
        }

    def get_all_scopes(self) -> dict[str, str]:
        return self._known_scopes()

    def get_available_scopes(
        self, application: Any = None, request: Any = None, *args: Any, **kwargs: Any
    ) -> list[str]:
        if application is None:
            return []
        client_id = getattr(application, "client_id", None)
        if not isinstance(client_id, str) or not client_id:
            return []

        try:
            from mcp_oauth_server.models import OAuthClient
            from mcp_oauth_server.client_lifecycle import (
                OAuthClientLifecycleError,
                validate_dot_application_projection,
            )
            registered = OAuthClient.objects.select_related("dot_application").filter(
                client_id=client_id
            ).first()
        except (ImportError, RuntimeError):
            # A registry lookup failure is not equivalent to an unregistered
            # legacy fixture. Never fall back to settings during an outage.
            return []
        if registered is not None:
            if registered.status != OAuthClient.Status.ACTIVE:
                return []
            try:
                validate_dot_application_projection(registered, application=application)
            except (OAuthClientLifecycleError, AttributeError, TypeError, ValueError):
                return []
            configured = registered.allowed_scopes
        else:
            # Legacy settings are never an implicit fallback; isolated tests
            # must opt in explicitly and production defaults to disabled.
            if getattr(settings, "MCP_OAUTH_ALLOW_LEGACY_SETTINGS_CLIENTS", False) is not True:
                return []
            enabled_clients = getattr(settings, "MCP_OAUTH_CLIENT_ENABLED", None)
            if not isinstance(enabled_clients, Mapping) or enabled_clients.get(client_id) is not True:
                return []
            policy = getattr(settings, "MCP_OAUTH_CLIENT_SCOPE_POLICY", None)
            if not isinstance(policy, Mapping):
                return []
            configured = policy.get(client_id)
        if not isinstance(configured, (list, tuple, set, frozenset)) or not configured:
            return []
        if any(not isinstance(scope, str) or not scope for scope in configured):
            return []

        allowed = set(configured)
        known = self._known_scopes()
        # A malformed policy entry must fail closed rather than partially grant.
        if len(allowed) != len(configured) or not allowed.issubset(known):
            return []
        return sorted(allowed)

    def get_default_scopes(
        self, application: Any = None, request: Any = None, *args: Any, **kwargs: Any
    ) -> list[str]:
        # Never silently widen a client grant by assigning default scopes.
        return []
