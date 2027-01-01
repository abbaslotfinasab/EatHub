"""Trusted composition for one-time TableSession guest-token issuance.

This application service is not an HTTP endpoint and registers no routes.
The caller supplies client_id and redirect_uri only from an already validated
authorization transaction. PKCE is verified by the persisted handoff consumer
before the irreversible one-time handoff is consumed.
"""
from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime
from urllib.parse import urlsplit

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


def _valid_pkce_exchange_inputs(redirect_uri: object, code_verifier: object) -> bool:
    if not isinstance(redirect_uri, str) or not redirect_uri:
        return False
    try:
        parsed = urlsplit(redirect_uri)
        if parsed.scheme != "https" or not parsed.netloc or parsed.username or parsed.password or parsed.fragment:
            return False
    except ValueError:
        return False
    return (
        isinstance(code_verifier, str)
        and 43 <= len(code_verifier) <= 128
        and code_verifier.isascii()
        and all(char.isalnum() or char in "-._~" for char in code_verifier)
    )


def issue_guest_access_token(
    raw_handoff_code: str,
    *,
    client_id: str,
    redirect_uri: str,
    code_verifier: str,
    settings_values: Mapping[str, object],
    now: datetime | None = None,
    handoff_consumer: Callable[..., object] | None = None,
    key_loader: Callable[..., SigningKey] | None = None,
) -> GuestAccessToken:
    """Consume a PKCE-bound handoff and issue a narrowly scoped signed guest JWT.

    settings_values, redirect registration, and key_loader are server-owned
    dependencies. client_id and redirect_uri must come from a validated OAuth
    transaction, never an MCP tool argument or untrusted browser field.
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
        or not _valid_pkce_exchange_inputs(redirect_uri, code_verifier)
    ):
        raise GuestTokenIssuanceError("The OAuth client or PKCE exchange is not authorized.")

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

    try:
        binding = handoff_consumer(
            raw_handoff_code,
            client_id=client_id,
            redirect_uri=redirect_uri,
            code_verifier=code_verifier,
        )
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
        raise GuestTokenIssuanceError("Guest authorization could not be completed.") from exc

    expires_in = int((claims.expires_at - claims.issued_at).total_seconds())
    return GuestAccessToken(access_token=token, token_type="Bearer", expires_in=expires_in)
