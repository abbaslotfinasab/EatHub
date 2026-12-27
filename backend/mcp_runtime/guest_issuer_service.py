"""Trusted composition for one-time TableSession guest-token issuance.

This application service is not an HTTP endpoint and does not register routes.
Its caller must pass the client ID from an already validated authorization
transaction. It consumes the handoff only after the persisted signer and client
allow-list have been validated.
"""
from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime

from mcp_oauth_server.config import IssuerConfigurationError, load_persisted_issuer_config
from mcp_oauth_server.signing import SigningKey
from mcp_runtime.guest_issuance import (
    GuestTokenIssuanceError,
    build_guest_access_token_claims,
    sign_guest_access_token,
)


@dataclass(frozen=True, slots=True)
class GuestAccessToken:
    """Bearer response data; never includes handoff or TableSession credentials."""

    access_token: str
    token_type: str
    expires_in: int


def issue_guest_access_token(
    raw_handoff_code: str,
    *,
    client_id: str,
    settings_values: Mapping[str, object],
    now: datetime | None = None,
    handoff_consumer: Callable[[str], object] | None = None,
    key_loader: Callable[..., SigningKey] | None = None,
) -> GuestAccessToken:
    """Consume one trusted handoff and issue a narrowly scoped signed guest JWT.

    settings_values and key_loader are server-owned dependencies. client_id
    must come from a successfully authenticated/authorized OAuth transaction,
    never from an MCP tool argument or untrusted browser field. The default key
    path decrypts only the configured active key from PostgreSQL.
    """
    if not isinstance(settings_values, Mapping):
        raise GuestTokenIssuanceError("Guest issuer configuration is unavailable.")
    if settings_values.get("MCP_OAUTH_GUEST_ISSUER_ENABLED") is not True:
        raise GuestTokenIssuanceError("Guest token issuance is disabled.")

    allowed_clients = settings_values.get("MCP_OAUTH_GUEST_CLIENT_IDS")
    if (
        not isinstance(allowed_clients, (set, frozenset, tuple, list))
        or not allowed_clients
        or any(not isinstance(value, str) or not value or value != value.strip() for value in allowed_clients)
        or not isinstance(client_id, str)
        or not client_id
        or client_id != client_id.strip()
        or client_id not in allowed_clients
    ):
        raise GuestTokenIssuanceError("The OAuth client is not authorized for guest issuance.")

    try:
        issuer_config = load_persisted_issuer_config(
            {
                "MCP_OAUTH_ISSUER": settings_values.get("MCP_OAUTH_GUEST_ISSUER"),
                "MCP_OAUTH_RESOURCE_AUDIENCE": settings_values.get("MCP_OAUTH_GUEST_RESOURCE_AUDIENCE"),
                "MCP_OAUTH_ACCESS_TOKEN_TTL_SECONDS": settings_values.get("MCP_OAUTH_GUEST_ACCESS_TOKEN_TTL_SECONDS"),
                "MCP_OAUTH_SIGNING_KEY_ID": settings_values.get("MCP_OAUTH_GUEST_SIGNING_KEY_ID"),
            },
            key_loader=key_loader,
        )
    except IssuerConfigurationError as exc:
        raise GuestTokenIssuanceError("The persisted guest signing configuration is unavailable.") from exc

    if handoff_consumer is None:
        from table_context.services import consume_handoff_for_oauth

        handoff_consumer = consume_handoff_for_oauth
    if not callable(handoff_consumer):
        raise GuestTokenIssuanceError("A trusted one-time handoff consumer is required.")

    # Key/config/client checks happen before the irreversible one-time consume.
    try:
        binding = handoff_consumer(raw_handoff_code)
        claims = build_guest_access_token_claims(
            binding,
            issuer=issuer_config.issuer,
            audience=issuer_config.resource_audience,
            client_id=client_id,
            now=now,
            max_lifetime_seconds=issuer_config.access_token_lifetime_seconds,
        )
        token = sign_guest_access_token(claims, signing_key=issuer_config.signing_key)
    except GuestTokenIssuanceError:
        raise
    except Exception as exc:
        # Do not expose raw handoff, DB, keyring, or cryptographic failure detail.
        raise GuestTokenIssuanceError("Guest authorization could not be completed.") from exc

    expires_in = int((claims.expires_at - claims.issued_at).total_seconds())
    return GuestAccessToken(access_token=token, token_type="Bearer", expires_in=expires_in)
