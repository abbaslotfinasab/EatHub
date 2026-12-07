"""Compose validated OAuth claims with the existing EatHub principal resolver.

Transport middleware is responsible for extracting the bearer token from the
Authorization header. This class accepts that token explicitly and never reads
MCP tool arguments or client-supplied actor/tenant metadata.
"""
from dataclasses import dataclass
from datetime import datetime
from mcp_sdk_spike.principal_context import (
    McpPrincipalContextResolver,
    ResolvedMcpContext,
    VerifiedExternalPrincipal,
)
from mcp_sdk_spike.token_validation_contract import OAuthAccessTokenValidator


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
    """Validate a bearer token, then resolve ExternalIdentity and live tenant."""

    def __init__(
        self,
        *,
        token_validator: OAuthAccessTokenValidator,
        principal_resolver: McpPrincipalContextResolver,
        expected_issuer: str,
        expected_audience: str,
        allowed_client_ids: frozenset[str],
    ) -> None:
        if not expected_issuer or not expected_audience:
            raise ValueError("Trusted issuer and resource audience are required.")
        if (
            not isinstance(allowed_client_ids, frozenset)
            or not allowed_client_ids
            or any(not isinstance(value, str) or not value.strip() for value in allowed_client_ids)
        ):
            raise ValueError("An explicit non-empty trusted client ID allow-list is required.")
        self._token_validator = token_validator
        self._principal_resolver = principal_resolver
        self._expected_issuer = expected_issuer
        self._expected_audience = expected_audience
        self._allowed_client_ids = allowed_client_ids

    def authenticate(
        self,
        *,
        bearer_token: str,
        business_selector: str,
        request_id: str,
        correlation_id: str,
        disclosure_purpose: str,
    ) -> AuthenticatedMcpInvocation:
        if not isinstance(bearer_token, str) or not bearer_token.strip():
            raise PermissionError("The MCP access token is not trusted.")

        validated = self._token_validator.validate_access_token(
            bearer_token=bearer_token,
            expected_issuer=self._expected_issuer,
            expected_audience=self._expected_audience,
        )
        # The validator must verify that the configured resource URL is present
        # in the token's aud claim. It projects that trusted resource URL here,
        # rather than forwarding an arbitrary or multi-valued provider claim.
        if (
            validated.issuer != self._expected_issuer
            or validated.audience != self._expected_audience
            or validated.client_id not in self._allowed_client_ids
        ):
            raise PermissionError("The MCP access token is not trusted.")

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
        return AuthenticatedMcpInvocation(
            context=resolved,
            token_expires_at=validated.expires_at,
        )
