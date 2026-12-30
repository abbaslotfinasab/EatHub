"""First-party, non-refreshable guest token issuance after a trusted OAuth exchange.

This service is deliberately not an HTTP endpoint and does not implement OAuth
authorization or PKCE. The caller must invoke it only after the authorization
server has validated the registered client, exact redirect URI, state and
S256 PKCE verifier. It consumes the handoff exactly once and never returns the
internal TableSession bearer.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Callable

from mcp_oauth_server.config import IssuerConfig
from mcp_oauth_server.signing import SigningKey
from mcp_runtime.guest_issuance import (
    GuestTokenIssuanceError,
    build_guest_access_token_claims,
    sign_guest_access_token,
)


class GuestOAuthExchangeError(Exception):
    """Generic failure for an unavailable or invalid guest authorization exchange."""


@dataclass(frozen=True, slots=True)
class GuestTokenResponse:
    access_token: str
    token_type: str
    expires_in: int


def _consume_handoff(raw_code: str):
    from table_context.services import consume_handoff_for_oauth
    return consume_handoff_for_oauth(raw_code)


def issue_guest_access_token(
    raw_handoff_code: str,
    *,
    client_id: str,
    allowed_client_ids: frozenset[str],
    issuer_config: IssuerConfig,
    signing_key_loader: Callable[[], SigningKey],
    handoff_consumer: Callable[[str], object] = _consume_handoff,
    now: datetime | None = None,
) -> GuestTokenResponse:
    """Consume one handoff and issue a short-lived guest access token.

    All client, issuer, audience and key inputs are trusted server-side
    configuration. client_id must come from the already-validated OAuth
    authorization transaction, never from an untrusted tool argument.
    """
    if (
        not isinstance(raw_handoff_code, str)
        or len(raw_handoff_code) != 32
        or not raw_handoff_code.isascii()
        or not raw_handoff_code.replace("-", "").replace("_", "").isalnum()
    ):
        raise GuestOAuthExchangeError("Guest authorization exchange is unavailable.")
    if (
        not isinstance(client_id, str)
        or not client_id
        or client_id != client_id.strip()
        or not isinstance(allowed_client_ids, frozenset)
        or client_id not in allowed_client_ids
    ):
        raise GuestOAuthExchangeError("Guest authorization exchange is unavailable.")
    if not isinstance(issuer_config, IssuerConfig) or not callable(signing_key_loader):
        raise GuestOAuthExchangeError("Guest authorization exchange is unavailable.")
    if not callable(handoff_consumer):
        raise GuestOAuthExchangeError("Guest authorization exchange is unavailable.")

    try:
        # Consumption is intentionally first and single-use. If signing fails,
        # the caller must restart with a fresh QR/handoff flow.
        binding = handoff_consumer(raw_handoff_code)
        current_time = now or datetime.now(timezone.utc)
        claims = build_guest_access_token_claims(
            binding,
            issuer=issuer_config.issuer,
            audience=issuer_config.resource_audience,
            client_id=client_id,
            now=current_time,
            max_lifetime_seconds=issuer_config.access_token_lifetime_seconds,
        )
        signing_key = signing_key_loader()
        token = sign_guest_access_token(claims, signing_key=signing_key)
        expires_in = int((claims.expires_at - claims.issued_at).total_seconds())
        if expires_in <= 0:
            raise GuestTokenIssuanceError("Guest token lifetime is empty.")
        return GuestTokenResponse(access_token=token, token_type="Bearer", expires_in=expires_in)
    except Exception as exc:
        # Do not leak whether a handoff exists, its state, or signing details.
        raise GuestOAuthExchangeError(
            "Guest authorization exchange is unavailable. Start a new QR session."
        ) from exc
