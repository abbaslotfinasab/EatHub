"""Fail-closed per-client OAuth scope policy for the isolated EatHub issuer."""
from collections.abc import Mapping
from typing import Any
from django.conf import settings
from oauth2_provider.scopes import BaseScopes

class EatHubClientScopes(BaseScopes):
    def _known_scopes(self):
        provider = getattr(settings, "OAUTH2_PROVIDER", {})
        scopes = provider.get("SCOPES", {}) if isinstance(provider, Mapping) else {}
        if not isinstance(scopes, Mapping):
            return {}
        return {name: description for name, description in scopes.items() if isinstance(name, str) and name and isinstance(description, str)}

    def get_all_scopes(self):
        return self._known_scopes()

    def get_available_scopes(self, application: Any = None, request: Any = None, *args: Any, **kwargs: Any):
        if application is None:
            return []
        client_id = getattr(application, "client_id", None)
        if not isinstance(client_id, str) or not client_id:
            return []
        enabled = getattr(settings, "MCP_OAUTH_CLIENT_ENABLED", None)
        if not isinstance(enabled, Mapping) or enabled.get(client_id) is not True:
            return []
        policy = getattr(settings, "MCP_OAUTH_CLIENT_SCOPE_POLICY", None)
        if not isinstance(policy, Mapping):
            return []
        configured = policy.get(client_id)
        if not isinstance(configured, (list, tuple, set, frozenset)) or not configured:
            return []
        if any(not isinstance(scope, str) or not scope for scope in configured):
            return []
        allowed, known = set(configured), self._known_scopes()
        if len(allowed) != len(configured) or not allowed.issubset(known):
            return []
        return sorted(allowed)

    def get_default_scopes(self, application: Any = None, request: Any = None, *args: Any, **kwargs: Any):
        return []
