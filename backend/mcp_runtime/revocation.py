"""Issuer-specific online revocation gate for MCP access-token validation.

Wraps a provider's cryptographic validator. The activity check runs after
signature/claim validation but before the caller can resolve a principal or
dispatch a capability. Only the explicitly configured DOT member issuer is
checked online; every non-member issuer must validate as an anonymous guest
and continue through the separate TableSession lifecycle.
"""
from __future__ import annotations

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
    ) -> bool:
        """Return True only for a currently active, unexpired, matching token."""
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
    ) -> bool:
        return self._checker.is_active(
            bearer_token=bearer_token,
            expected_client_id=client_id,
            expected_audience=audience,
            expected_scopes=scopes,
        )


class MemberRevocationAwareValidator:
    """Require online DOT activity for one exact member-token issuer."""

    def __init__(
        self,
        *,
        delegate: OAuthAccessTokenValidator,
        member_issuer: str,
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
        self._delegate = delegate
        self._member_issuer = member_issuer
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
            if validated.principal_kind != TokenPrincipalKind.RESTAURANT_MEMBER:
                raise AccessTokenValidationError("The MCP access token is not trusted.")
            try:
                active = self._activity_checker.is_active(
                    bearer_token=bearer_token,
                    client_id=validated.client_id,
                    audience=validated.audience,
                    scopes=validated.scopes,
                )
            except Exception as exc:
                # A database/introspection outage must never become authorization.
                raise AccessTokenValidationError(
                    "The MCP access token is not trusted."
                ) from exc
            if active is not True:
                raise AccessTokenValidationError("The MCP access token is not trusted.")
        elif validated.principal_kind != TokenPrincipalKind.ANONYMOUS_CUSTOMER:
            # Every non-member issuer in this runtime is a guest issuer. Never
            # let its claims enter the restaurant-member identity resolver.
            raise AccessTokenValidationError("The MCP access token is not trusted.")
        return validated
