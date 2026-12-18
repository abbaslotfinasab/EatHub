"""Strict RFC 9068-style JWT access-token validation using issuer JWKS.

This adapter is provider-neutral: it validates a configured issuer/resource
profile, but it does not implement OAuth authorization, token issuance,
introspection, account linking, or provider-specific revocation APIs.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Protocol
from urllib.parse import urlparse

import jwt
from jwt import PyJWKClient

from mcp_runtime.token_contract import (
    AccessTokenValidationError,
    TokenPrincipalKind,
    ValidatedAccessToken,
)


class SigningKeyResolver(Protocol):
    def get_signing_key_from_jwt(self, token: str): ...


@dataclass(frozen=True, slots=True)
class JwksValidationConfig:
    issuer: str
    audience: str
    jwks_url: str
    allowed_algorithms: frozenset[str] = frozenset({"RS256", "ES256"})
    accepted_token_types: frozenset[str] = frozenset({"at+jwt", "application/at+jwt"})
    leeway_seconds: int = 30
    max_token_lifetime_seconds: int = 900
    jwks_cache_seconds: int = 300
    network_timeout_seconds: float = 3.0

    def __post_init__(self) -> None:
        for value, label in (
            (self.issuer, "Issuer"),
            (self.audience, "Resource audience"),
            (self.jwks_url, "JWKS URL"),
        ):
            if not isinstance(value, str) or not value or value != value.strip():
                raise ValueError(f"{label} must be an absolute HTTPS URL.")
            try:
                parsed = urlparse(value)
                port = parsed.port
            except ValueError as exc:
                raise ValueError(f"{label} contains an invalid port.") from exc
            if (
                parsed.scheme != "https"
                or not parsed.hostname
                or parsed.username
                or parsed.password
                or parsed.query
                or parsed.fragment
                or any(character.isspace() or ord(character) < 32 or character == "\\" for character in value)
                or (port is not None and not 1 <= port <= 65535)
            ):
                raise ValueError(f"{label} must be a valid absolute HTTPS URL.")
        if not self.allowed_algorithms or not self.allowed_algorithms.issubset(
            {"RS256", "RS384", "RS512", "ES256", "ES384", "PS256", "PS384", "PS512"}
        ):
            raise ValueError("Only explicitly allow-listed asymmetric JWT algorithms are supported.")
        if not self.accepted_token_types or not self.accepted_token_types.issubset(
            {"at+jwt", "application/at+jwt"}
        ):
            raise ValueError("Only RFC 9068 access-token typ values are supported.")
        if not 0 <= self.leeway_seconds <= 120:
            raise ValueError("JWT clock-skew leeway must be between 0 and 120 seconds.")
        if not 30 <= self.max_token_lifetime_seconds <= 3600:
            raise ValueError("Maximum access-token lifetime must be between 30 and 3600 seconds.")
        if not 30 <= self.jwks_cache_seconds <= 3600:
            raise ValueError("JWKS cache lifetime must be between 30 and 3600 seconds.")
        if not 0.2 <= self.network_timeout_seconds <= 10:
            raise ValueError("JWKS network timeout must be between 0.2 and 10 seconds.")


class JwksAccessTokenValidator:
    """Validate signed JWT access tokens and emit only a minimal trusted projection.

    Unknown kid values are delegated to PyJWKClient, which refreshes the JWKS
    document on a cache miss. Algorithms and token typ are checked before key
    resolution; issuer, resource audience and time claims are verified by
    PyJWT before any application principal is constructed.
    """

    def __init__(
        self,
        *,
        config: JwksValidationConfig,
        jwks_client: SigningKeyResolver | None = None,
    ) -> None:
        self.config = config
        self._jwks = jwks_client or PyJWKClient(
            config.jwks_url,
            cache_keys=True,
            lifespan=config.jwks_cache_seconds,
            timeout=config.network_timeout_seconds,
        )

    def validate_access_token(
        self,
        *,
        bearer_token: str,
        expected_issuer: str,
        expected_audience: str,
    ) -> ValidatedAccessToken:
        if (
            not isinstance(bearer_token, str)
            or not bearer_token
            or len(bearer_token) > 16384
            or expected_issuer != self.config.issuer
            or expected_audience != self.config.audience
        ):
            raise AccessTokenValidationError("The MCP access token is not trusted.")

        try:
            header = jwt.get_unverified_header(bearer_token)
            algorithm = header.get("alg")
            token_type = header.get("typ")
            key_id = header.get("kid")
            if (
                algorithm not in self.config.allowed_algorithms
                or token_type not in self.config.accepted_token_types
                or not isinstance(key_id, str)
                or not key_id
                or len(key_id) > 256
            ):
                raise AccessTokenValidationError("The MCP access token is not trusted.")

            signing_key = self._jwks.get_signing_key_from_jwt(bearer_token)
            claims = jwt.decode(
                bearer_token,
                signing_key.key,
                algorithms=sorted(self.config.allowed_algorithms),
                issuer=self.config.issuer,
                audience=self.config.audience,
                leeway=self.config.leeway_seconds,
                options={
                    "require": ["iss", "sub", "aud", "exp", "iat", "jti", "client_id", "scope", "principal_kind"],
                    "verify_signature": True,
                    "verify_iss": True,
                    "verify_aud": True,
                    "verify_exp": True,
                    "verify_nbf": True,
                    "verify_iat": True,
                },
            )

            audience_claim = claims["aud"]
            if isinstance(audience_claim, str):
                audiences = (audience_claim,)
            elif (
                isinstance(audience_claim, list)
                and audience_claim
                and all(isinstance(value, str) and value for value in audience_claim)
            ):
                audiences = tuple(audience_claim)
            else:
                raise AccessTokenValidationError("The MCP access token is not trusted.")
            if self.config.audience not in audiences:
                raise AccessTokenValidationError("The MCP access token is not trusted.")

            client_id = claims["client_id"]
            authorized_party = claims.get("azp")
            if (
                not isinstance(client_id, str)
                or not client_id.strip()
                or (authorized_party is not None and authorized_party != client_id)
            ):
                raise AccessTokenValidationError("The MCP access token is not trusted.")

            raw_scopes = claims["scope"]
            if (
                not isinstance(raw_scopes, str)
                or not raw_scopes
                or any(not part or any(ch.isspace() for ch in part) for part in raw_scopes.split(" "))
            ):
                raise AccessTokenValidationError("The MCP access token is not trusted.")
            scopes = frozenset(raw_scopes.split(" "))
            if len(scopes) != len(raw_scopes.split(" ")):
                raise AccessTokenValidationError("The MCP access token is not trusted.")

            principal_kind = TokenPrincipalKind(claims["principal_kind"])
            session_id = claims.get("table_session_id")
            if principal_kind == TokenPrincipalKind.RESTAURANT_MEMBER:
                if session_id is not None:
                    raise AccessTokenValidationError("The MCP access token is not trusted.")
            elif (
                not isinstance(session_id, str)
                or not session_id.isascii()
                or not session_id.isdecimal()
                or session_id.startswith("0")
                or len(session_id) > 19
                or int(session_id) > 9223372036854775807
            ):
                # A guest binding is a canonical positive BigAutoField identifier,
                # never a free-form provider subject or an unbounded lookup key.
                raise AccessTokenValidationError("The MCP access token is not trusted.")

            issued_at_epoch = claims["iat"]
            expires_at_epoch = claims["exp"]
            if (
                isinstance(issued_at_epoch, bool)
                or isinstance(expires_at_epoch, bool)
                or not isinstance(issued_at_epoch, (int, float))
                or not isinstance(expires_at_epoch, (int, float))
                or expires_at_epoch <= issued_at_epoch
                or expires_at_epoch - issued_at_epoch > self.config.max_token_lifetime_seconds
            ):
                raise AccessTokenValidationError("The MCP access token is not trusted.")

            subject = claims["sub"]
            issuer = claims["iss"]
            if not isinstance(subject, str) or not subject.strip() or not isinstance(issuer, str):
                raise AccessTokenValidationError("The MCP access token is not trusted.")
            if (
                principal_kind == TokenPrincipalKind.ANONYMOUS_CUSTOMER
                and subject != f"guest-table-session:{session_id}"
            ):
                # The signed subject and signed TableSession locator must be
                # one inseparable guest principal; neither may contradict the other.
                raise AccessTokenValidationError("The MCP access token is not trusted.")

            token_id = claims["jti"]
            if not isinstance(token_id, str) or not token_id.strip() or len(token_id) > 256:
                raise AccessTokenValidationError("The MCP access token is not trusted.")

            return ValidatedAccessToken(
                issuer=issuer,
                subject=subject,
                audience=self.config.audience,
                client_id=client_id,
                principal_kind=principal_kind,
                scopes=scopes,
                issued_at=datetime.fromtimestamp(issued_at_epoch, tz=timezone.utc),
                expires_at=datetime.fromtimestamp(expires_at_epoch, tz=timezone.utc),
                table_session_id=session_id,
                token_id=token_id,
                key_id=key_id,
            )
        except AccessTokenValidationError:
            raise
        except (jwt.PyJWTError, KeyError, TypeError, ValueError, OverflowError, OSError) as exc:
            # Never expose the raw token, decoded claims, key URL or provider error.
            raise AccessTokenValidationError("The MCP access token is not trusted.") from exc
