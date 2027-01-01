"""Isolated MCP composition for account-scoped business discovery."""
from __future__ import annotations

from accounts.capabilities.business_memberships import DISCLOSURE_PURPOSE, VERSION, build_business_memberships_capability_registry
from mcp_sdk_spike.django_adapter_composition import build_django_mcp_capability_adapter
from mcp_sdk_spike.token_validation_contract import OAuthScopePolicy, OAuthScopeRequirement

BUSINESS_MEMBERSHIPS_PUBLICATION_ALLOWLIST = {
    "businesses.list_mine": ("businesses.list_mine", VERSION),
}


def build_business_memberships_oauth_scope_policy() -> OAuthScopePolicy:
    return OAuthScopePolicy((OAuthScopeRequirement(
        capability_id="businesses.list_mine",
        required_scopes=frozenset({"eathub:mcp:read"}),
    ),))


def build_business_memberships_mcp_capability_adapter(
    *, token_validator, principal_resolver, expected_issuer: str,
    expected_audience: str, allowed_client_ids: frozenset[str], rate_limiter,
):
    """Compose the isolated read adapter; it does not mount a route or enable production."""
    if rate_limiter is None:
        raise ValueError("An explicit account_business_discovery rate limiter is required.")
    return build_django_mcp_capability_adapter(
        registry=build_business_memberships_capability_registry(),
        token_validator=token_validator,
        principal_resolver=principal_resolver,
        expected_issuer=expected_issuer,
        expected_audience=expected_audience,
        allowed_client_ids=allowed_client_ids,
        disclosure_purpose=DISCLOSURE_PURPOSE,
        oauth_scope_policy=build_business_memberships_oauth_scope_policy(),
        publication_allowlist=BUSINESS_MEMBERSHIPS_PUBLICATION_ALLOWLIST,
        rate_limiter=rate_limiter,
    )
