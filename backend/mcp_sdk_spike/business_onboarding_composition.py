"""Explicit Django-backed MCP composition for account business onboarding."""
from __future__ import annotations

from mcp_sdk_spike.django_adapter_composition import build_django_mcp_capability_adapter
from mcp_sdk_spike.token_validation_contract import (
    OAuthScopePolicy,
    OAuthScopeRequirement,
)

BUSINESS_ONBOARDING_PUBLICATION_ALLOWLIST = {
    "businesses.create": ("businesses.create", "1.0.0"),
}


def build_business_onboarding_oauth_scope_policy() -> OAuthScopePolicy:
    return OAuthScopePolicy((
        OAuthScopeRequirement(
            capability_id="businesses.create",
            required_scopes=frozenset({"business:create"}),
        ),
    ))


def build_business_onboarding_mcp_capability_adapter(
    *,
    token_validator,
    principal_resolver,
    expected_issuer: str,
    expected_audience: str,
    allowed_client_ids: frozenset[str],
    rate_limiter=None,
):
    """Compose the onboarding tool without mounting an HTTP or production route."""
    from accounts.capabilities.business_onboarding import (
        DISCLOSURE_PURPOSE,
        build_business_onboarding_capability_registry,
    )

    return build_django_mcp_capability_adapter(
        registry=build_business_onboarding_capability_registry(),
        token_validator=token_validator,
        principal_resolver=principal_resolver,
        expected_issuer=expected_issuer,
        expected_audience=expected_audience,
        allowed_client_ids=allowed_client_ids,
        disclosure_purpose=DISCLOSURE_PURPOSE,
        oauth_scope_policy=build_business_onboarding_oauth_scope_policy(),
        publication_allowlist=BUSINESS_ONBOARDING_PUBLICATION_ALLOWLIST,
        rate_limiter=rate_limiter,
    )
