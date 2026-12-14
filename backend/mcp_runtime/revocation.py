"""Issuer-specific online revocation gate for MCP access-token validation.

Wraps a provider's cryptographic validator. The activity check runs after
signature/claim validation but before the caller can resolve a principal or
dispatch a capability. Only the explicitly configured DOT member issuer is
checked online; only explicitly configured guest issuers may validate as
anonymous guests and continue through the separate TableSession lifecycle.
"""
from __future__ import annotations

from collections.abc import Iterable
from typing import Protocol
from urllib.parse import urlsplit

from mcp_runtime.token_contract import (
    AccessTokenValidationError,
    OAuthAccessTokenValidator,
    TokenPrincipalKind,
    ValidatedAccessToken,
)


class MemberAccessTokenActivityChecker(Protocol):
    """Authoritative same-DOT-database lookup or authenticated introspection."""

    def is_active(
        self,
        *,
        bearer_token: str,
        client_id: str,
        audience: str,
        scopes: frozenset[str],
        key_id: str,
    ) -> bool:
        """Return True only for a currently active, unexpired, matching token and signing key."""
        ...


class DotCompatibleActivityChecker(Protocol):
    """Signature exposed by the Django OAuth Toolkit activity checker."""

    def is_active(
        self,
        *,
        bearer_token: str,
        expected_client_id: str,
        expected_audience: str,
        expected_scopes: frozenset[str],
        expected_key_id: str,
    ) -> bool:
        ...


class DotActivityCheckerAdapter:
    """Adapt DOT's explicit expected_* arguments to the provider-neutral port."""

    def __init__(self, *, checker: DotCompatibleActivityChecker) -> None:
        if checker is None:
            raise ValueError("A DOT activity checker is required.")
        self._checker = checker

    def is_active(
        self,
        *,
        bearer_token: str,
        client_id: str,
        audience: str,
        scopes: frozenset[str],
        key_id: str,
    ) -> bool:
        return self._checker.is_active(
            bearer_token=bearer_token,
            expected_client_id=client_id,
            expected_audience=audience,
            expected_scopes=scopes,
            expected_key_id=key_id,
        )


class MemberRevocationAwareValidator:
    """Require online DOT activity for one exact member-token issuer."""

    def __init__(
        self,
        *,
        delegate: OAuthAccessTokenValidator,
        member_issuer: str,
        guest_issuers: Iterable[str],
        activity_checker: MemberAccessTokenActivityChecker,
    ) -> None:
        parsed_issuer = urlsplit(member_issuer) if isinstance(member_issuer, str) else None
        if (
            parsed_issuer is None
            or parsed_issuer.scheme != "https"
            or not parsed_issuer.hostname
            or parsed_issuer.username is not None
            or parsed_issuer.password is not None
            or any(character.isspace() for character in member_issuer)
        ):
            raise ValueError("An exact HTTPS member issuer is required.")
        if activity_checker is None:
            raise ValueError("A mandatory member-token activity checker is required.")
        if isinstance(guest_issuers, (str, bytes)):
            raise ValueError("Guest issuers must be an explicit collection of HTTPS issuer URLs.")
        guests = frozenset(guest_issuers)
        if member_issuer in guests:
            raise ValueError("The member issuer cannot also be a guest issuer.")
        for issuer in guests:
            parsed = urlsplit(issuer) if isinstance(issuer, str) else None
            if (
                parsed is None or parsed.scheme != "https" or not parsed.hostname
                or parsed.username is not None or parsed.password is not None
                or any(character.isspace() for character in issuer)
            ):
                raise ValueError("Every guest issuer must be an exact HTTPS issuer URL.")
        self._delegate = delegate
        self._member_issuer = member_issuer
        self._guest_issuers = guests
        self._activity_checker = activity_checker

    def validate_access_token(
        self,
        *,
        bearer_token: str,
        expected_issuer: str | None,
        expected_audience: str,
    ) -> ValidatedAccessToken:
        # The delegate performs all cryptographic and protocol checks first.
        validated = self._delegate.validate_access_token(
            bearer_token=bearer_token,
            expected_issuer=expected_issuer,
            expected_audience=expected_audience,
        )
        if not isinstance(validated, ValidatedAccessToken):
            raise AccessTokenValidationError("The MCP access token is not trusted.")

        if validated.issuer == self._member_issuer:
            if validated.principal_kind != TokenPrincipalKind.RESTAURANT_MEMBER or not validated.key_id:
                raise AccessTokenValidationError("The MCP access token is not trusted.")
            try:
                active = self._activity_checker.is_active(
                    bearer_token=bearer_token,
                    client_id=validated.client_id,
                    audience=validated.audience,
                    scopes=validated.scopes,
                    key_id=validated.key_id,
                )
            except Exception as exc:
                # A database/introspection outage must never become authorization.
                raise AccessTokenValidationError(
                    "The MCP access token is not trusted."
                ) from exc
            if active is not True:
                raise AccessTokenValidationError("The MCP access token is not trusted.")
        elif (
            validated.issuer not in self._guest_issuers
            or validated.principal_kind != TokenPrincipalKind.ANONYMOUS_CUSTOMER
        ):
            # Unknown or unclassified issuers are never implicitly treated as guests.
            raise AccessTokenValidationError("The MCP access token is not trusted.")
        return validated
