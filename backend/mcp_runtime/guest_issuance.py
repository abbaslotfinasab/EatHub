"""Constrained TableSession guest-token claims and canonical signing primitive.

This module does not consume handoffs, import an OAuth provider, or expose an
HTTP endpoint. Callers must supply the trusted handoff binding and an active
persisted SigningKey resolved by the application composition layer.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Protocol
from urllib.parse import urlsplit
from uuid import uuid4

from mcp_oauth_server.signing import (\n    SigningConfigurationError,\n    SigningKey,\n    build_jwks,\n    sign_access_token,\n)


GUEST_MENU_SCOPE = "eathub:menu:search"
DEFAULT_MAX_LIFETIME_SECONDS = 900
MAX_ALLOWED_LIFETIME_SECONDS = 900


class GuestTokenIssuanceError(Exception):
    """A trusted guest binding or issuance configuration is invalid."""


class GuestSessionBinding(Protocol):
    """Minimal trusted result returned by consume_handoff_for_oauth."""

    table_session_id: int
    expires_at: datetime


@dataclass(frozen=True, slots=True)
class GuestAccessTokenClaims:
    """Only claims a provider adapter is permitted to sign for a guest."""

    issuer: str
    audience: str
    client_id: str
    subject: str
    principal_kind: str
    table_session_id: str
    issued_at: datetime
    expires_at: datetime
    token_id: str
    scopes: frozenset[str]

    def __post_init__(self) -> None:
        if self.principal_kind != "anonymous_customer":
            raise ValueError("Guest token principal kind is fixed.")
        if (
            not isinstance(self.table_session_id, str)
            or not self.table_session_id
            or len(self.table_session_id) > 20
            or not self.table_session_id.isascii()
            or not self.table_session_id.isdigit()
            or self.table_session_id.startswith("0")
            or int(self.table_session_id) > 9223372036854775807
        ):
            raise ValueError("Guest token requires a canonical TableSession ID.")
        if self.subject != f"guest-table-session:{self.table_session_id}":
            raise ValueError("Guest token subject must be derived from its TableSession.")
        if self.scopes != frozenset({GUEST_MENU_SCOPE}):
            raise ValueError("Guest token scopes must be restricted to menu search.")
        for value in (self.issued_at, self.expires_at):
            if (
                not isinstance(value, datetime)
                or value.tzinfo is None
                or value.utcoffset() is None
            ):
                raise ValueError("Guest token timestamps must be timezone-aware.")
        if self.expires_at <= self.issued_at:
            raise ValueError("Guest token expiry must follow issuance.")
        if not isinstance(self.token_id, str) or not self.token_id or len(self.token_id) > 256:
            raise ValueError("Guest token ID must be a bounded non-empty string.")
        if not isinstance(self.scopes, frozenset) or any(
            not isinstance(scope, str) or not scope or not scope.strip()
            for scope in self.scopes
        ):
            raise ValueError("Guest token scopes must be a frozenset of non-empty strings.")
        if (self.expires_at - self.issued_at).total_seconds() > MAX_ALLOWED_LIFETIME_SECONDS:
            raise ValueError("Guest token lifetime exceeds the hard maximum.")


def _https_identifier(value: object, label: str) -> str:
    if not isinstance(value, str) or not value or value != value.strip():
        raise GuestTokenIssuanceError(f"{label} is unavailable.")
    if any(character.isspace() or ord(character) < 32 or character == "\\" for character in value):
        raise GuestTokenIssuanceError(f"{label} is invalid.")
    try:
        parsed = urlsplit(value)
        port = parsed.port
    except ValueError as exc:
        raise GuestTokenIssuanceError(f"{label} is invalid.") from exc
    if (
        parsed.scheme != "https"
        or not parsed.hostname
        or parsed.username
        or parsed.password
        or parsed.query
        or parsed.fragment
        or (port is not None and not 1 <= port <= 65535)
    ):
        raise GuestTokenIssuanceError(f"{label} must be a valid HTTPS identifier.")
    return value


def build_guest_access_token_claims(
    binding: GuestSessionBinding,
    *,
    issuer: str,
    audience: str,
    client_id: str,
    now: datetime | None = None,
    max_lifetime_seconds: int = DEFAULT_MAX_LIFETIME_SECONDS,
) -> GuestAccessTokenClaims:
    """Build constrained guest claims from a consumed, server-derived binding.

    The caller must pass the object returned by consume_handoff_for_oauth;
    request headers, tool arguments and browser-provided tenant/session IDs are
    never inputs. Signing and key management belong to a provider adapter.
    """
    issuer = _https_identifier(issuer, "Guest token issuer")
    audience = _https_identifier(audience, "Guest token audience")
    if not isinstance(client_id, str) or not client_id or client_id != client_id.strip():
        raise GuestTokenIssuanceError("Registered guest client is unavailable.")

    issued_at = now or datetime.now(timezone.utc)
    if not isinstance(issued_at, datetime) or issued_at.tzinfo is None or issued_at.utcoffset() is None:
        raise GuestTokenIssuanceError("Guest token issuance time must be timezone-aware.")

    if (
        isinstance(max_lifetime_seconds, bool)
        or not isinstance(max_lifetime_seconds, int)
        or not 1 <= max_lifetime_seconds <= MAX_ALLOWED_LIFETIME_SECONDS
    ):
        raise GuestTokenIssuanceError("Guest token lifetime configuration is invalid.")

    try:
        session_id = binding.table_session_id
        session_expiry = binding.expires_at
    except (AttributeError, TypeError) as exc:
        raise GuestTokenIssuanceError("Guest session binding is unavailable.") from exc

    if isinstance(session_id, bool) or not isinstance(session_id, int) or session_id <= 0:
        raise GuestTokenIssuanceError("Guest session binding is invalid.")
    if (
        not isinstance(session_expiry, datetime)
        or session_expiry.tzinfo is None
        or session_expiry.utcoffset() is None
    ):
        raise GuestTokenIssuanceError("Guest session expiry is invalid.")

    issued_at = issued_at.astimezone(timezone.utc)
    session_expiry = session_expiry.astimezone(timezone.utc)
    if session_expiry <= issued_at:
        raise GuestTokenIssuanceError("Guest TableSession is expired.")

    expires_at = min(
        session_expiry,
        issued_at + timedelta(seconds=max_lifetime_seconds),
    )
    if expires_at <= issued_at:
        raise GuestTokenIssuanceError("Guest token lifetime is empty.")

    canonical_id = str(session_id)
    return GuestAccessTokenClaims(
        issuer=issuer,
        audience=audience,
        client_id=client_id,
        subject=f"guest-table-session:{canonical_id}",
        principal_kind="anonymous_customer",
        table_session_id=canonical_id,
        issued_at=issued_at,
        expires_at=expires_at,
        token_id=str(uuid4()),
        scopes=frozenset({GUEST_MENU_SCOPE}),
    )



def sign_guest_access_token(
    claims: GuestAccessTokenClaims,
    *,
    signing_key: SigningKey,
) -> str:
    """Sign constrained guest claims with the canonical first-party key type.

    The caller must resolve the active key through the persisted signing-key
    adapter. This function accepts no PEM, environment value, or client input;
    it is a signing primitive, not an endpoint or key-management system.
    """
    if not isinstance(claims, GuestAccessTokenClaims):
        raise GuestTokenIssuanceError("A validated guest claims object is required.")
    if not isinstance(signing_key, SigningKey):
        raise GuestTokenIssuanceError("A validated persisted signing key is required.")

    issued_at = int(claims.issued_at.timestamp())
    expires_at = int(claims.expires_at.timestamp())
    if expires_at <= issued_at or expires_at - issued_at > MAX_ALLOWED_LIFETIME_SECONDS:
        raise GuestTokenIssuanceError("Guest token lifetime is invalid.")

    payload = {
        "iss": claims.issuer,
        "aud": claims.audience,
        "sub": claims.subject,
        "client_id": claims.client_id,
        "principal_kind": claims.principal_kind,
        "table_session_id": claims.table_session_id,
        "iat": issued_at,
        "exp": expires_at,
        "jti": claims.token_id,
        "scope": " ".join(sorted(claims.scopes)),
    }
    try:
        # Validate key ID and public projection before allowing it to sign.
        build_jwks((signing_key,))
        return sign_access_token(
            payload,
            signing_key,
            issuer=claims.issuer,
            resource_audience=claims.audience,
            max_lifetime_seconds=MAX_ALLOWED_LIFETIME_SECONDS,
            now=issued_at,
        )
    except SigningConfigurationError as exc:
        raise GuestTokenIssuanceError("Guest token signing policy rejected the key or claims.") from exc
