"""Online activity check for Django OAuth Toolkit-issued access JWTs.

The bearer is hashed in memory using DOT's TokenChecksumField algorithm.
No raw bearer or reusable digest is persisted by this adapter. DOT is imported
lazily so the provider-neutral runtime remains importable in environments
where the optional authorization-server dependency is not installed.
"""
from __future__ import annotations

import hashlib
from collections.abc import Callable
from typing import Any


def _get_dot_signing_key_model():
    try:
        from mcp_oauth_server.models import OAuthSigningKey
    except ImportError as exc:
        raise RuntimeError("EatHub OAuth signing-key registry is required for member-token validation.") from exc
    return OAuthSigningKey


def _get_dot_access_token_model():
    try:
        from oauth2_provider.models import get_access_token_model
    except ImportError as exc:
        raise RuntimeError("Django OAuth Toolkit is required for member-token revocation checks.") from exc
    return get_access_token_model()


class DotAccessTokenActivityChecker:
    """Return active only when the authoritative DOT row still exists and matches."""

    def __init__(
        self,
        *,
        access_token_model_provider: Callable[[], Any] = _get_dot_access_token_model,
        signing_key_model_provider: Callable[[], Any] = _get_dot_signing_key_model,
    ) -> None:
        if not callable(access_token_model_provider) or not callable(signing_key_model_provider):
            raise ValueError("DOT token and EatHub signing-key model providers are required.")
        self._access_token_model_provider = access_token_model_provider
        self._signing_key_model_provider = signing_key_model_provider

    def is_active(
        self,
        *,
        bearer_token: str,
        expected_client_id: str,
        expected_audience: str,
        expected_scopes: frozenset[str],
        expected_key_id: str,
    ) -> bool:
        if (
            not isinstance(bearer_token, str)
            or not bearer_token
            or len(bearer_token) > 16384
            or not isinstance(expected_client_id, str)
            or not expected_client_id.strip()
            or not isinstance(expected_audience, str)
            or not expected_audience.strip()
            or not isinstance(expected_key_id, str)
            or not expected_key_id
            or len(expected_key_id) > 256
            or not isinstance(expected_scopes, frozenset)
            or any(not isinstance(scope, str) or not scope.strip() for scope in expected_scopes)
        ):
            return False

        # Client disablement is an online kill switch: existing JWTs stop
        # authorizing immediately, even before their cryptographic expiry.
        try:
            from django.conf import settings
            enabled_clients = getattr(settings, "MCP_OAUTH_CLIENT_ENABLED", None)
        except Exception:
            return False
        try:
            from mcp_oauth_server.models import OAuthClient
            registered = OAuthClient.objects.filter(client_id=expected_client_id).first()
        except (ImportError, RuntimeError):
            registered = None
        if registered is not None:
            if registered.status != OAuthClient.Status.ACTIVE:
                return False
        elif not isinstance(enabled_clients, dict) or enabled_clients.get(expected_client_id) is not True:
            return False

        # This database lookup is the emergency-revocation kill switch. It is
        # deliberately independent of JWKS cache state: a signature may still
        # verify with a cached public key, but a revoked kid must never authorize.
        try:
            signing_key_model = self._signing_key_model_provider()
            signing_key = signing_key_model.objects.filter(key_id=expected_key_id).first()
        except Exception:
            # Registry outages or missing registry configuration fail closed.
            return False
        if signing_key is None or signing_key.status not in {
            signing_key_model.Status.ACTIVE,
            signing_key_model.Status.VERIFY_ONLY,
        }:
            return False

        checksum = hashlib.sha256(bearer_token.encode("utf-8")).hexdigest()
        model = self._access_token_model_provider()
        record = (
            model.objects.select_related("application")
            .filter(token_checksum=checksum)
            .first()
        )
        if record is None or record.is_expired():
            return False
        application = getattr(record, "application", None)
        if application is None or application.client_id != expected_client_id:
            return False
        resources = record.resource or []
        if not isinstance(resources, (list, tuple)) or expected_audience not in resources:
            return False

        stored_scopes = frozenset((record.scope or "").split())
        return stored_scopes == expected_scopes
