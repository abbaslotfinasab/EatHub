"""Isolated MCP SDK composition for the confirmed business-profile write."""
from __future__ import annotations
from accounts.capabilities.business_profile_update import DISCLOSURE_PURPOSE, VERSION, build_business_profile_update_capability_registry
from mcp_sdk_spike.django_adapter_composition import build_django_mcp_capability_adapter
from mcp_sdk_spike.token_validation_contract import OAuthScopePolicy, OAuthScopeRequirement

BUSINESS_PROFILE_UPDATE_PUBLICATION_ALLOWLIST = {
    "businesses.update_profile": ("businesses.update_profile", VERSION),
}


def build_business_profile_update_oauth_scope_policy() -> OAuthScopePolicy:
    return OAuthScopePolicy((OAuthScopeRequirement(
        capability_id="businesses.update_profile",
        required_scopes=frozenset({"business:profile:update"}),
    ),))


def build_business_profile_update_mcp_capability_adapter(
    *, token_validator, principal_resolver, expected_issuer: str,
    expected_audience: str, allowed_client_ids: frozenset[str],
    confirmation_coordinator, rate_limiter,
):
    """Compose the isolated confirmation-capable SDK adapter; no route is mounted."""
    if confirmation_coordinator is None:
        raise ValueError("An explicit EatHub confirmation coordinator is required.")
    if rate_limiter is None:
        raise ValueError("An explicit business_profile_mutation rate limiter is required.")
    return build_django_mcp_capability_adapter(
        registry=build_business_profile_update_capability_registry(),
        token_validator=token_validator,
        principal_resolver=principal_resolver,
        expected_issuer=expected_issuer,
        expected_audience=expected_audience,
        allowed_client_ids=allowed_client_ids,
        disclosure_purpose=DISCLOSURE_PURPOSE,
        oauth_scope_policy=build_business_profile_update_oauth_scope_policy(),
        publication_allowlist=BUSINESS_PROFILE_UPDATE_PUBLICATION_ALLOWLIST,
        rate_limiter=rate_limiter,
        confirmation_coordinator=confirmation_coordinator,
    )
