"""Isolated OAuth/MCP composition for confirmed restaurant menu mutations."""
from __future__ import annotations

from accounts.capabilities.business_menu_mutations import (
    DISCLOSURE_PURPOSE, VERSION, build_business_menu_mutation_capability_registry,
)
from mcp_sdk_spike.django_adapter_composition import build_django_mcp_capability_adapter
from mcp_sdk_spike.token_validation_contract import OAuthScopePolicy, OAuthScopeRequirement

MENU_MUTATION_CAPABILITIES = (
    "menus.create", "menus.update", "menus.delete",
    "menus.create_item", "menus.update_item", "menus.delete_item",
)
BUSINESS_MENU_MUTATION_PUBLICATION_ALLOWLIST = {
    capability_id: (capability_id, VERSION)
    for capability_id in MENU_MUTATION_CAPABILITIES
}


def build_business_menu_mutation_oauth_scope_policy() -> OAuthScopePolicy:
    return OAuthScopePolicy(tuple(
        OAuthScopeRequirement(
            capability_id=capability_id,
            required_scopes=frozenset({"menu:write"}),
        )
        for capability_id in MENU_MUTATION_CAPABILITIES
    ))


def build_business_menu_mutation_mcp_capability_adapter(
    *, token_validator, principal_resolver, expected_issuer: str,
    expected_audience: str, allowed_client_ids: frozenset[str],
    confirmation_coordinator, rate_limiter,
):
    if confirmation_coordinator is None:
        raise ValueError("An explicit EatHub confirmation coordinator is required.")
    if rate_limiter is None:
        raise ValueError("An explicit business_menu_mutation rate limiter is required.")
    return build_django_mcp_capability_adapter(
        registry=build_business_menu_mutation_capability_registry(),
        token_validator=token_validator,
        principal_resolver=principal_resolver,
        expected_issuer=expected_issuer,
        expected_audience=expected_audience,
        allowed_client_ids=allowed_client_ids,
        disclosure_purpose=DISCLOSURE_PURPOSE,
        oauth_scope_policy=build_business_menu_mutation_oauth_scope_policy(),
        publication_allowlist=BUSINESS_MENU_MUTATION_PUBLICATION_ALLOWLIST,
        rate_limiter=rate_limiter,
        confirmation_coordinator=confirmation_coordinator,
    )
