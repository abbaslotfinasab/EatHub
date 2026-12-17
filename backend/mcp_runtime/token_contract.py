"""Provider-neutral contract for validating remote MCP OAuth access tokens.

This module deliberately contains no JWT decoder, JWKS fetcher, OAuth endpoint,
or provider SDK. A provider adapter may return ValidatedAccessToken only after
performing the cryptographic and protocol checks documented by the contract.
"""
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from typing import Protocol


class AccessTokenValidationError(Exception):
    """A bearer token is absent, malformed, expired, or not trusted."""


class TokenPrincipalKind(StrEnum):
    """Signed EatHub principal mode carried by a validated access token."""

    RESTAURANT_MEMBER = "restaurant_member"
    ANONYMOUS_CUSTOMER = "anonymous_customer"


@dataclass(frozen=True, slots=True)
class ValidatedAccessToken:
    """Minimal claims emitted by a successful server-side token validator.

    Raw bearer tokens and raw provider claims are intentionally not retained.
    Issuer and subject are opaque, case-sensitive identifiers. A guest
    TableSession is a request principal, never a durable EatHub customer.
    """

    issuer: str = field(repr=False)
    subject: str = field(repr=False)
    audience: str = field(repr=False)
    client_id: str = field(repr=False)
    principal_kind: TokenPrincipalKind
    scopes: frozenset[str]
    issued_at: datetime
    expires_at: datetime
    table_session_id: str | None = field(default=None, repr=False)
    token_id: str | None = field(default=None, repr=False)
    # Trusted JWT header kid, captured only after signature validation. Used by
    # the online member-token gate to enforce emergency key revocation despite JWKS caches.
    key_id: str | None = field(default=None, repr=False)

    def __post_init__(self) -> None:
        for name, value in (
            ("Issuer", self.issuer),
            ("Subject", self.subject),
            ("Audience", self.audience),
            ("Client ID", self.client_id),
        ):
            if not isinstance(value, str) or not value or not value.strip():
                raise ValueError(f"{name} must be a non-empty string.")
        if not isinstance(self.principal_kind, TokenPrincipalKind):
            raise ValueError("Token principal kind must be a recognized enum value.")
        if self.principal_kind == TokenPrincipalKind.RESTAURANT_MEMBER:
            if self.table_session_id is not None:
                raise ValueError("Restaurant-member tokens cannot carry a table session binding.")
        else:
            session_id = self.table_session_id
            if (
                not isinstance(session_id, str)
                or not session_id
                or len(session_id) > 20
                or not session_id.isascii()
                or not session_id.isdigit()
                or session_id.startswith("0")
            ):
                raise ValueError("Anonymous-customer tokens require a canonical table session ID.")
        if not isinstance(self.scopes, frozenset) or any(
            not isinstance(scope, str) or not scope or not scope.strip()
            for scope in self.scopes
        ):
            raise ValueError("Scopes must be a frozenset of non-empty strings.")
        for value in (self.issued_at, self.expires_at):
            if (
                not isinstance(value, datetime)
                or value.tzinfo is None
                or value.utcoffset() is None
            ):
                raise ValueError("Token timestamps must be timezone-aware.")
        if self.expires_at <= self.issued_at:
            raise ValueError("Token expiry must be later than token issuance.")
        if self.key_id is not None and (not isinstance(self.key_id, str) or not self.key_id or len(self.key_id) > 256):
            raise ValueError("Signing key ID must be a bounded non-empty string when supplied.")
        if self.token_id is not None and (
            not isinstance(self.token_id, str)
            or not self.token_id
            or not self.token_id.strip()
        ):
            raise ValueError("Token ID must be a non-empty string when supplied.")

    def __repr__(self) -> str:
        return (
            "ValidatedAccessToken("
            "issuer=<redacted>, subject=<redacted>, audience=<redacted>, "
            f"client_id=<redacted>, principal_kind={self.principal_kind.value!r}, "
            f"scopes={self.scopes!r}, issued_at={self.issued_at!r}, "
            f"expires_at={self.expires_at!r}, "
            "table_session_id=<redacted>, token_id=<redacted>, key_id=<redacted>)"
        )


class OAuthAccessTokenValidator(Protocol):
    """Cryptographic validation port implemented by a selected provider adapter.

    Implementations MUST:
    - accept only Bearer access tokens, never ID tokens or arbitrary JWTs;
    - allow-list signing algorithms and verify the signature using trusted,
      issuer-bound keys (including safe JWKS rotation);
    - compare issuer exactly with the configured issuer; require the configured
      resource URL to be a member of the JWT aud claim (which may contain
      multiple audiences), then project that canonical configured resource URL
      as ValidatedAccessToken.audience;
    - validate exp, nbf and iat with bounded clock skew;
    - validate token type, client identity, required protocol claims and
      revocation/session state where the provider supports it;
    - cryptographically verify the explicit principal-mode claim. For
      anonymous_customer, verify the signed table-session binding claim and
      reject a simultaneous restaurant-member identity mode. For
      restaurant_member, reject any table-session binding claim;
    - reject unknown key IDs, algorithm confusion, unsigned tokens, malformed
      claims, missing resource audiences and ambiguous audience encodings;
    - never log or return the raw token or unfiltered provider claims.

    The returned value is a minimal, validated projection, not a raw JWT decode.
    Principal mode and table-session binding are authority-bearing claims:
    callers must never construct this projection from request headers, MCP
    metadata, tool arguments, or an unverified token payload.
    """

    def validate_access_token(
        self,
        *,
        bearer_token: str,
        expected_issuer: str | None,
        expected_audience: str,
    ) -> ValidatedAccessToken:
        """Validate a token or raise AccessTokenValidationError."""
        ...


@dataclass(frozen=True, slots=True)
class OAuthScopeRequirement:
    """Explicit OAuth scope requirement for one published MCP capability."""

    capability_id: str
    required_scopes: frozenset[str]

    def __post_init__(self) -> None:
        if not isinstance(self.capability_id, str) or not self.capability_id.strip():
            raise ValueError("Capability ID is required.")
        if not isinstance(self.required_scopes, frozenset) or not self.required_scopes:
            raise ValueError("At least one OAuth scope is required.")
        if any(
            not isinstance(scope, str) or not scope or not scope.strip()
            for scope in self.required_scopes
        ):
            raise ValueError("OAuth scopes must be non-empty strings.")


class OAuthScopeDeniedError(Exception):
    """The validated access token lacks a capability's required OAuth scope."""


class OAuthScopePolicy:
    """Enforce OAuth scopes separately from EatHub RBAC permission codes."""

    def __init__(self, requirements: tuple[OAuthScopeRequirement, ...]) -> None:
        self._requirements = {item.capability_id: item.required_scopes for item in requirements}
        if len(self._requirements) != len(requirements):
            raise ValueError("Duplicate capability scope requirements are not allowed.")

    def authorize(self, *, capability_id: str, granted_scopes: frozenset[str]) -> None:
        required = self._requirements.get(capability_id)
        if required is None:
            raise OAuthScopeDeniedError("No OAuth scope policy is configured.")
        if not required.issubset(granted_scopes):
            raise OAuthScopeDeniedError("The access token lacks a required OAuth scope.")
