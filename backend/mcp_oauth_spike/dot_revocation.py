"""Same-database online activity checks for DOT-issued RFC 9068 access JWTs."""
from __future__ import annotations

import hashlib
from dataclasses import dataclass

from oauth2_provider.models import get_access_token_model


@dataclass(frozen=True, slots=True)
class DotAccessTokenActivityChecker:
    """Check a cryptographically validated bearer against the authoritative DOT store."""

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
        checksum = hashlib.sha256(bearer_token.encode("utf-8")).hexdigest()
        model = get_access_token_model()
        record = model.objects.select_related("application").filter(token_checksum=checksum).first()
        if record is None or record.is_expired():
            return False
        if record.application.client_id != expected_client_id:
            return False
        if expected_audience not in (record.resource or []):
            return False
        return frozenset((record.scope or "").split()) == expected_scopes
