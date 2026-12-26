"""Resolve first-party EatHub member JWT subjects to active local Users.

The first-party OAuth issuer signs sub as the authenticated Django User
primary key. This adapter is intentionally distinct from ExternalIdentity
persistence: external IdP subjects must use the separately approved,
provider+issuer+subject linking workflow.
"""

from __future__ import annotations

from urllib.parse import urlsplit

from django.contrib.auth import get_user_model


_MAX_SIGNED_BIGINT = 9_223_372_036_854_775_807


class DjangoFirstPartyMemberSubjectResolver:
    """Resolve only canonical User-PK subjects from one pinned EatHub issuer."""

    def __init__(self, *, trusted_issuer: str) -> None:
        if not isinstance(trusted_issuer, str) or not trusted_issuer:
            raise ValueError("A trusted first-party issuer is required.")
        try:
            parsed = urlsplit(trusted_issuer)
            parsed.port
        except ValueError as exc:
            raise ValueError("The first-party issuer must be a valid HTTPS URL.") from exc
        if (
            parsed.scheme != "https"
            or not parsed.hostname
            or parsed.username is not None
            or parsed.password is not None
            or parsed.query
            or parsed.fragment
            or any(character.isspace() for character in trusted_issuer)
        ):
            raise ValueError("The first-party issuer must be a valid HTTPS URL.")
        self._trusted_issuer = trusted_issuer

    def resolve_active_user_id(self, *, issuer: str, subject: str) -> int | None:
        """Return the active local User ID for an exact issuer/canonical PK pair."""
        if issuer != self._trusted_issuer:
            return None
        if (
            not isinstance(subject, str)
            or not subject
            or len(subject) > 19
            or not subject.isascii()
            or not subject.isdecimal()
            or subject.startswith("0")
        ):
            return None
        user_id = int(subject)
        if user_id <= 0 or user_id > _MAX_SIGNED_BIGINT:
            return None

        User = get_user_model()
        return (
            User._default_manager.filter(pk=user_id, is_active=True)
            .values_list("pk", flat=True)
            .first()
        )
