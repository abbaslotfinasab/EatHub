"""First-party, non-refreshable guest token issuance after a PKCE exchange.

The caller must validate the registered client and exact redirect URI before
invoking this service. The handoff consumer independently verifies the
persisted S256 challenge, client binding and redirect binding while consuming
the one-time TableSession handoff.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Callable
from urllib.parse import urlsplit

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


def _consume_handoff(
    raw_code: str, *, client_id: str, redirect_uri: str, code_verifier: str,
):
    from table_context.services import consume_handoff_for_oauth
    return consume_handoff_for_oauth(
        raw_code, client_id=client_id, redirect_uri=redirect_uri, code_verifier=code_verifier,
    )


def issue_guest_access_token(
    raw_handoff_code: str,
    *,
    client_id: str,
    allowed_client_ids: frozenset[str],
    redirect_uri: str,
    code_verifier: str,
    issuer_config: IssuerConfig,
    signing_key_loader: Callable[[], SigningKey],
    handoff_consumer: Callable[..., object] = _consume_handoff,
    now: datetime | None = None,
) -> GuestTokenResponse:
    """Verify a bound S256 PKCE exchange, consume once, and issue a guest bearer.

    Client, issuer, audience and key inputs are trusted server-side
    configuration. Client and redirect values must come from the already
    validated OAuth authorization transaction, never untrusted tool claims.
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
        or not _valid_pkce_exchange_inputs(redirect_uri, code_verifier)
        or not callable(signing_key_loader)
        or not isinstance(issuer_config, IssuerConfig)
        or not callable(handoff_consumer)
    ):
        raise GuestOAuthExchangeError("Guest authorization exchange is unavailable.")

    try:
        # The consumer verifies client + redirect + S256 and consumes the
        # handoff in one transaction. Signing failure never restores the code.
        binding = handoff_consumer(
            raw_handoff_code,
            client_id=client_id,
            redirect_uri=redirect_uri,
            code_verifier=code_verifier,
        )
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
        raise GuestOAuthExchangeError(
            "Guest authorization exchange is unavailable. Start a new QR session."
        ) from exc



def _redeem_authorization_code(
    raw_authorization_code: str, *, client_id: str, redirect_uri: str, code_verifier: str,
):
    from table_context.services import redeem_guest_oauth_authorization_code
    return redeem_guest_oauth_authorization_code(
        raw_authorization_code,
        client_id=client_id,
        redirect_uri=redirect_uri,
        code_verifier=code_verifier,
    )


def issue_guest_access_token_from_authorization_code(
    raw_authorization_code: str,
    *,
    client_id: str,
    allowed_client_ids: frozenset[str],
    redirect_uri: str,
    code_verifier: str,
    issuer_config: IssuerConfig,
    signing_key_loader: Callable[[], SigningKey],
    authorization_code_redeemer: Callable[..., object] = _redeem_authorization_code,
    now: datetime | None = None,
) -> GuestTokenResponse:
    """Exchange the separate OAuth authorization code, never the QR handoff."""
    if (
        not isinstance(raw_authorization_code, str)
        or not 43 <= len(raw_authorization_code) <= 128
        or not raw_authorization_code.isascii()
        or not raw_authorization_code.replace("-", "").replace("_", "").isalnum()
        or not isinstance(client_id, str)
        or not client_id
        or client_id != client_id.strip()
        or not isinstance(allowed_client_ids, frozenset)
        or client_id not in allowed_client_ids
        or not _valid_pkce_exchange_inputs(redirect_uri, code_verifier)
        or not callable(signing_key_loader)
        or not isinstance(issuer_config, IssuerConfig)
        or not callable(authorization_code_redeemer)
    ):
        raise GuestOAuthExchangeError("Guest authorization exchange is unavailable.")

    try:
        binding = authorization_code_redeemer(
            raw_authorization_code,
            client_id=client_id,
            redirect_uri=redirect_uri,
            code_verifier=code_verifier,
        )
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
        raise GuestOAuthExchangeError(
            "Guest authorization exchange is unavailable. Start a new QR session."
        ) from exc
