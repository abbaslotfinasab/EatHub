"""Compose validated OAuth claims with the correct EatHub principal resolver.

Transport middleware is responsible for extracting the bearer token from the
Authorization header. This class accepts that token explicitly and never reads
MCP tool arguments or client-supplied actor/tenant metadata.
"""
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from urllib.parse import urlsplit

from mcp_sdk_spike.guest_session_context import GuestTableSessionContextResolver
from mcp_sdk_spike.principal_context import (
    McpPrincipalContextResolver,
    ResolvedMcpContext,
    VerifiedExternalPrincipal,
)
from mcp_sdk_spike.token_validation_contract import (
    OAuthAccessTokenValidator,
    TokenPrincipalKind,
    ValidatedAccessToken,
)


@dataclass(frozen=True, slots=True)
class AuthenticatedMcpInvocation:
    """Resolved server-side actor/tenant plus validated OAuth token metadata."""

    context: ResolvedMcpContext
    token_expires_at: datetime

    @property
    def execution(self):
        return self.context.execution

    @property
    def oauth_scopes(self) -> frozenset[str]:
        return self.context.oauth_scopes


class OAuthMcpContextAuthenticator:
    """Validate a bearer, then resolve member or guest context independently."""

    def __init__(
        self,
        *,
        token_validator: OAuthAccessTokenValidator,
        principal_resolver: McpPrincipalContextResolver,
        expected_issuer: str | None = None,
        trusted_issuers: frozenset[str] | None = None,
        expected_audience: str,
        allowed_client_ids: frozenset[str] | None = None,
        allowed_client_ids_by_issuer: Mapping[str, frozenset[str]] | None = None,
        guest_context_resolver: GuestTableSessionContextResolver | None = None,
    ) -> None:
        if not isinstance(expected_audience, str) or not expected_audience.strip():
            raise ValueError("A trusted resource audience is required.")
        if trusted_issuers is None:
            if not isinstance(expected_issuer, str) or not expected_issuer.strip():
                raise ValueError("A trusted issuer or explicit issuer allow-list is required.")
            parsed = urlsplit(expected_issuer)
            if (
                parsed.scheme != "https" or not parsed.hostname
                or parsed.username is not None or parsed.password is not None
                or any(character.isspace() for character in expected_issuer)
            ):
                raise ValueError("The trusted issuer must be an absolute HTTPS URL.")
            configured_issuers = frozenset({expected_issuer})
        else:
            if (
                expected_issuer is not None
                or not isinstance(trusted_issuers, frozenset)
                or not trusted_issuers
                or any(
                    not isinstance(value, str) or not value.strip()
                    or urlsplit(value).scheme != "https"
                    or not urlsplit(value).hostname
                    or urlsplit(value).username is not None
                    or urlsplit(value).password is not None
                    or any(character.isspace() for character in value)
                    for value in trusted_issuers
                )
            ):
                raise ValueError("Configure one HTTPS issuer or a non-empty HTTPS issuer allow-list.")
            configured_issuers = trusted_issuers
        if allowed_client_ids_by_issuer is not None:
            if (
                not isinstance(allowed_client_ids_by_issuer, Mapping)
                or set(allowed_client_ids_by_issuer) != set(configured_issuers)
                or any(
                    not isinstance(client_ids, frozenset) or not client_ids
                    or any(not isinstance(value, str) or not value.strip() for value in client_ids)
                    for client_ids in allowed_client_ids_by_issuer.values()
                )
            ):
                raise ValueError("Every trusted issuer must have its own non-empty client ID allow-list.")
            client_map = dict(allowed_client_ids_by_issuer)
            legacy_clients = None
        else:
            if len(configured_issuers) != 1:
                raise ValueError("Multi-issuer authentication requires issuer-specific client ID allow-lists.")
            if (
                not isinstance(allowed_client_ids, frozenset) or not allowed_client_ids
                or any(not isinstance(value, str) or not value.strip() for value in allowed_client_ids)
            ):
                raise ValueError("An explicit non-empty trusted client ID allow-list is required.")
            client_map = {next(iter(configured_issuers)): allowed_client_ids}
            legacy_clients = allowed_client_ids
        self._token_validator = token_validator
        self._principal_resolver = principal_resolver
        self._guest_context_resolver = guest_context_resolver
        self._expected_issuer = expected_issuer
        self._trusted_issuers = configured_issuers
        self._multi_issuer_mode = trusted_issuers is not None
        self._expected_audience = expected_audience
        self._allowed_client_ids_by_issuer = client_map
        self._allowed_client_ids = legacy_clients

    def authenticate(
        self,
        *,
        bearer_token: str,
        business_selector: str | None,
        request_id: str,
        correlation_id: str,
        disclosure_purpose: str,
    ) -> AuthenticatedMcpInvocation:
        if not isinstance(bearer_token, str) or not bearer_token.strip():
            raise PermissionError("The MCP access token is not trusted.")

        validated = self._token_validator.validate_access_token(
            bearer_token=bearer_token,
            expected_issuer=None if self._multi_issuer_mode else self._expected_issuer,
            expected_audience=self._expected_audience,
        )
        if not isinstance(validated, ValidatedAccessToken):
            raise PermissionError("The MCP access token is not trusted.")

        # The validator must verify that the configured resource URL is present
        # in the token's aud claim and project that canonical resource URL.
        if (
            validated.issuer not in self._trusted_issuers
            or validated.audience != self._expected_audience
            or validated.client_id not in self._allowed_client_ids_by_issuer.get(validated.issuer, frozenset())
        ):
            raise PermissionError("The MCP access token is not trusted.")

        if validated.principal_kind == TokenPrincipalKind.ANONYMOUS_CUSTOMER:
            if self._guest_context_resolver is None:
                raise PermissionError("The MCP guest context is not authorized.")
            # business_selector is deliberately not passed: guest tenant/table
            # context comes only from the signed session binding + live DB row.
            resolved = self._guest_context_resolver.resolve(
                token=validated,
                request_id=request_id,
                correlation_id=correlation_id,
                disclosure_purpose=disclosure_purpose,
            )
        elif validated.principal_kind == TokenPrincipalKind.RESTAURANT_MEMBER:
            if validated.table_session_id is not None:
                raise PermissionError("The MCP principal is not authorized.")
            principal = VerifiedExternalPrincipal(
                issuer=validated.issuer,
                subject=validated.subject,
                audience=validated.audience,
                client_id=validated.client_id,
                oauth_scopes=validated.scopes,
            )
            resolved = self._principal_resolver.resolve(
                principal=principal,
                business_selector=business_selector,
                request_id=request_id,
                correlation_id=correlation_id,
                disclosure_purpose=disclosure_purpose,
            )
        else:
            raise PermissionError("The MCP principal is not authorized.")

        return AuthenticatedMcpInvocation(
            context=resolved,
            token_expires_at=validated.expires_at,
        )
