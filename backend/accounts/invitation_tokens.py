"""Opaque, single-use invitation token primitives.

Only the raw value returned by `generate_invitation_token` may be sent to a
recipient. Persist `digest_invitation_token(raw_token)`, never the raw token.
"""

import hashlib
import hmac
import secrets

from django.conf import settings


def generate_invitation_token() -> str:
    """Return a cryptographically random URL-safe invitation secret."""
    return secrets.token_urlsafe(32)


def digest_invitation_token(raw_token: str) -> str:
    """Return a keyed SHA-256 digest suitable for persistence.

    HMAC prevents a database-only disclosure from becoming a reusable token
    verifier. The application SECRET_KEY must be protected and stable for the
    lifetime of outstanding invitations.
    """
    if not isinstance(raw_token, str) or not raw_token:
        raise ValueError("Invitation token must be a non-empty string.")
    key = settings.SECRET_KEY.encode("utf-8")
    return hmac.new(key, raw_token.encode("utf-8"), hashlib.sha256).hexdigest()


def invitation_token_matches(raw_token: str, stored_digest: str) -> bool:
    """Compare a presented raw token with its persisted digest safely."""
    if not isinstance(stored_digest, str) or not stored_digest:
        return False
    try:
        candidate = digest_invitation_token(raw_token)
    except ValueError:
        return False
    return hmac.compare_digest(candidate, stored_digest)
