"""Lazy, fail-closed adapter for online Django OAuth Toolkit revocation checks.

The module is safe to import while OAuth is disabled: DOT models and Django
settings are resolved only when is_active is called. It never accepts token
claims as authority; callers must first validate signature, issuer, audience,
type, expiry, client and scopes.
"""
from __future__ import annotations

import hashlib
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class DotAccessTokenActivityChecker:
    """Check a cryptographically validated bearer against the authoritative DOT DB.

    This adapter is valid only when the resource server shares the issuer's
    authoritative database. Remote resource servers must use authenticated
    introspection instead. Disabled or missing client policy always denies.
    """

    def is_active(
        self,
        *,
        bearer_token: str,
        expected_client_id: str,
        expected_audience: str,
        expected_scopes: frozenset[str],
    ) -> bool:
        if (
            not isinstance(bearer_token, str)
            or not bearer_token
            or len(bearer_token) > 16384
            or not isinstance(expected_client_id, str)
            or not expected_client_id.strip()
            or not isinstance(expected_audience, str)
            or not expected_audience.strip()
            or not isinstance(expected_scopes, frozenset)
            or not expected_scopes
        ):
            return False

        try:
            from django.conf import settings
            from oauth2_provider.models import get_access_token_model
        except (ImportError, RuntimeError):
            return False

        try:
            enabled_clients = getattr(settings, "MCP_OAUTH_CLIENT_ENABLED", None)
        except Exception:
            return False
        if (
            not isinstance(enabled_clients, dict)
            or enabled_clients.get(expected_client_id) is not True
        ):
            return False

        checksum = hashlib.sha256(bearer_token.encode("utf-8")).hexdigest()
        try:
            record = (
                get_access_token_model().objects.select_related("application")
                .filter(token_checksum=checksum)
                .first()
            )
            if record is None or record.is_expired():
                return False
            if record.application.client_id != expected_client_id:
                return False
            if expected_audience not in (record.resource or []):
                return False
            return frozenset((record.scope or "").split()) == expected_scopes
        except Exception:
            # Database/model/configuration failures are never treated as active.
            return False
