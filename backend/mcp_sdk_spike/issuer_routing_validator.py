"""Allow-listed multi-issuer routing for independently trusted OAuth issuers.

The unverified issuer is ONLY a lookup key into a fixed local mapping. The
selected provider validator must independently verify signature, exact issuer,
audience, token type and claims using its own fixed issuer/JWKS configuration.
"""
from __future__ import annotations

from collections.abc import Mapping
from urllib.parse import urlsplit

import jwt

from mcp_sdk_spike.token_validation_contract import (
    AccessTokenValidationError,
    OAuthAccessTokenValidator,
    ValidatedAccessToken,
)


class IssuerRoutingAccessTokenValidator:
    """Route to one fixed cryptographic validator per explicitly trusted issuer."""

    def __init__(
        self, *, validators_by_issuer: Mapping[str, OAuthAccessTokenValidator]
    ) -> None:
        if not isinstance(validators_by_issuer, Mapping) or not validators_by_issuer:
            raise ValueError("At least one explicitly configured issuer validator is required.")
        validators = dict(validators_by_issuer)
        for issuer, validator in validators.items():
            parsed = urlsplit(issuer) if isinstance(issuer, str) else None
            if (
                parsed is None or parsed.scheme != "https" or not parsed.hostname
                or parsed.username is not None or parsed.password is not None
                or any(character.isspace() for character in issuer) or validator is None
            ):
                raise ValueError("Every trusted issuer needs an HTTPS URL and validator.")
        self._validators_by_issuer = validators

    @property
    def trusted_issuers(self) -> frozenset[str]:
        return frozenset(self._validators_by_issuer)

    def validate_access_token(
        self, *, bearer_token: str, expected_issuer: str | None,
        expected_audience: str,
    ) -> ValidatedAccessToken:
        if (
            expected_issuer is not None or not isinstance(bearer_token, str)
            or not bearer_token or len(bearer_token) > 16384
            or not isinstance(expected_audience, str) or not expected_audience.strip()
        ):
            raise AccessTokenValidationError("The MCP access token is not trusted.")
        try:
            # Unverified iss is used solely to select a validator from this
            # fixed map; it never triggers discovery, network access or trust.
            claims = jwt.decode(
                bearer_token,
                options={
                    "verify_signature": False, "verify_exp": False,
                    "verify_nbf": False, "verify_iat": False,
                    "verify_aud": False, "verify_iss": False,
                },
            )
            issuer = claims.get("iss") if isinstance(claims, dict) else None
            if not isinstance(issuer, str) or not issuer:
                raise AccessTokenValidationError("The MCP access token is not trusted.")
            validator = self._validators_by_issuer.get(issuer)
            if validator is None:
                raise AccessTokenValidationError("The MCP access token is not trusted.")
            validated = validator.validate_access_token(
                bearer_token=bearer_token,
                expected_issuer=issuer,
                expected_audience=expected_audience,
            )
            if (
                not isinstance(validated, ValidatedAccessToken)
                or validated.issuer != issuer
                or validated.audience != expected_audience
            ):
                raise AccessTokenValidationError("The MCP access token is not trusted.")
            return validated
        except AccessTokenValidationError:
            raise
        except (jwt.PyJWTError, TypeError, ValueError, KeyError) as exc:
            raise AccessTokenValidationError(
                "The MCP access token is not trusted."
            ) from exc
