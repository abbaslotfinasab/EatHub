"""Explicit dependency-injected composition for the isolated MCP OAuth spike.

No provider is selected here. The caller must supply a reviewed token validator
and member principal resolver. The resulting context factory is not mounted or
exposed as a production ASGI application by this module.
"""
from mcp_sdk_spike.guest_session_context import (
    ActiveTableSessionLookup,
    GuestTableSessionContextResolver,
)
from mcp_sdk_spike.oauth_context_authenticator import OAuthMcpContextAuthenticator
from mcp_sdk_spike.principal_context import McpPrincipalContextResolver
from mcp_sdk_spike.table_session_lookup import DjangoTableSessionLookup
from mcp_sdk_spike.token_validation_contract import OAuthAccessTokenValidator
from mcp_sdk_spike.trusted_context_factory import McpOAuthTrustedContextFactory
from mcp_sdk_spike.trust_domain_registry import CapabilityTrustDomainRegistry


def build_trusted_mcp_context_factory(
    *,
    token_validator: OAuthAccessTokenValidator,
    principal_resolver: McpPrincipalContextResolver,
    expected_issuer: str,
    expected_audience: str,
    allowed_client_ids: frozenset[str],
    disclosure_purpose: str | None = None,
    trust_domains: CapabilityTrustDomainRegistry | None = None,
    session_lookup: ActiveTableSessionLookup | None = None,
) -> McpOAuthTrustedContextFactory:
    """Compose the provider-neutral trust boundary without selecting a vendor."""
    guest_resolver = GuestTableSessionContextResolver(
        session_lookup=session_lookup or DjangoTableSessionLookup(),
    )
    authenticator = OAuthMcpContextAuthenticator(
        token_validator=token_validator,
        principal_resolver=principal_resolver,
        guest_context_resolver=guest_resolver,
        expected_issuer=expected_issuer,
        expected_audience=expected_audience,
        allowed_client_ids=allowed_client_ids,
    )
    return McpOAuthTrustedContextFactory(
        authenticator=authenticator,
        disclosure_purpose=disclosure_purpose,
        trust_domains=trust_domains,
    )
