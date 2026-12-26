"""Same-database online activity checks for DOT-issued RFC 9068 access JWTs.

The bearer value is hashed in memory using DOT's token-checksum algorithm.
No raw token or reusable digest is persisted by this adapter. DOT revocation
deletes the AccessToken row (and its bound refresh token), so absence is a
fail-closed result. This adapter is valid only when the resource server can
query the authoritative DOT database; remote deployments must use authenticated
online introspection instead.
"""
from __future__ import annotations

import hashlib
from dataclasses import dataclass

from django.conf import settings

from oauth2_provider.models import get_access_token_model


@dataclass(frozen=True, slots=True)
class DotAccessTokenActivityChecker:
    """Check that a cryptographically validated bearer still has a live DOT row.

    Call only after JWT signature, issuer, audience, type, time, client and
    scope validation. This check adds online revocation visibility; it does
    not replace cryptographic validation or live EatHub RBAC/TableSession
    authorization.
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
        ):
            return False

        # Matches DOT 3.4.2 TokenChecksumField / revoke_token implementation.
        enabled_clients = getattr(settings, "MCP_OAUTH_CLIENT_ENABLED", None)
        if (
            not isinstance(enabled_clients, dict)
            or enabled_clients.get(expected_client_id) is not True
        ):
            return False

        checksum = hashlib.sha256(bearer_token.encode("utf-8")).hexdigest()
        access_token_model = get_access_token_model()
        record = (
            access_token_model.objects.select_related("application")
            .filter(token_checksum=checksum)
            .first()
        )
        if record is None or record.is_expired():
            return False
        if record.application.client_id != expected_client_id:
            return False
        if expected_audience not in (record.resource or []):
            return False

        stored_scopes = frozenset((record.scope or "").split())
        return stored_scopes == expected_scopes
