"""Unified restaurant-member MCP composition for EatHub management workflows.

The registry combines account onboarding, business profile, invitations,
confirmed menu mutations and the complete restaurant-order workflow. Each tool
retains its own server-selected disclosure purpose and OAuth scope. This helper
does not mount an HTTP route, provision OAuth clients, or activate an environment.
"""
from __future__ import annotations

from capabilities.confirmation_coordinator import ConfirmationCoordinator
from capabilities.registry import CapabilityRegistry
from mcp_sdk_spike.django_adapter_composition import (
    build_django_mcp_capability_adapter,
    build_invitation_oauth_scope_policy,
)
from mcp_sdk_spike.token_validation_contract import (
    OAuthScopePolicy,
    OAuthScopeRequirement,
)
from accounts.capabilities.business_onboarding import (
    DISCLOSURE_PURPOSE as BUSINESS_ONBOARDING_PURPOSE,
    build_business_onboarding_capability_registry,
)
from accounts.capabilities.business_profile import (
    DISCLOSURE_PURPOSE as BUSINESS_PROFILE_PURPOSE,
    build_business_profile_capability_registry,
)
from accounts.capabilities.invitations import (
    DISCLOSURE_PURPOSE as INVITATIONS_PURPOSE,
    INVITATION_PUBLICATION_ALLOWLIST,
    build_invitation_capability_registry,
)
from accounts.capabilities.business_menu_mutations import (
    DISCLOSURE_PURPOSE as MENU_MUTATIONS_PURPOSE,
    BUSINESS_MENU_MUTATION_PUBLICATION_ALLOWLIST,
    build_business_menu_mutation_capability_registry,
)
from mcp_sdk_spike.business_onboarding_composition import (
    build_business_onboarding_oauth_scope_policy,
)
from mcp_sdk_spike.business_profile_composition import (
    build_business_profile_oauth_scope_policy,
)
from mcp_sdk_spike.business_menu_mutations_composition import (
    build_business_menu_mutation_oauth_scope_policy,
)
from mcp_sdk_spike.restaurant_member_orders_composition import (
    RESTAURANT_MEMBER_ORDERS_PUBLICATION_ALLOWLIST,
    build_restaurant_member_orders_oauth_scope_policy,
    build_restaurant_member_orders_registry,
)
from products.capabilities.orders_list import DISCLOSURE_PURPOSE as ORDERS_PURPOSE


EATHUB_MCP_PUBLICATION_ALLOWLIST = {
    **{
        "businesses.create": ("businesses.create", "1.0.0"),
        "businesses.get_profile": ("businesses.get_profile", "1.0.0"),
    },
    **INVITATION_PUBLICATION_ALLOWLIST,
    **BUSINESS_MENU_MUTATION_PUBLICATION_ALLOWLIST,
    **RESTAURANT_MEMBER_ORDERS_PUBLICATION_ALLOWLIST,
}

EATHUB_MCP_DISCLOSURE_PURPOSES = {
    "businesses.create": BUSINESS_ONBOARDING_PURPOSE,
    "businesses.get_profile": BUSINESS_PROFILE_PURPOSE,
    **{capability_id: INVITATIONS_PURPOSE for capability_id in INVITATION_PUBLICATION_ALLOWLIST},
    **{capability_id: MENU_MUTATIONS_PURPOSE for capability_id in BUSINESS_MENU_MUTATION_PUBLICATION_ALLOWLIST},
    **{capability_id: ORDERS_PURPOSE for capability_id in RESTAURANT_MEMBER_ORDERS_PUBLICATION_ALLOWLIST},
}


def build_eathub_mcp_registry() -> CapabilityRegistry:
    """Combine the existing canonical registries without changing their handlers."""
    builders = (
        build_business_onboarding_capability_registry,
        build_business_profile_capability_registry,
        build_invitation_capability_registry,
        build_business_menu_mutation_capability_registry,
        build_restaurant_member_orders_registry,
    )
    registry = CapabilityRegistry()
    for build_registry in builders:
        for definition in build_registry().definitions():
            registry.register(definition)

    actual = {
        (definition.capability_id, definition.version)
        for definition in registry.definitions()
    }
    expected = set(EATHUB_MCP_PUBLICATION_ALLOWLIST.values())
    if actual != expected:
        raise RuntimeError(
            "The unified EatHub registry does not match its exact publication allow-list."
        )
    if set(EATHUB_MCP_DISCLOSURE_PURPOSES) != set(EATHUB_MCP_PUBLICATION_ALLOWLIST):
        raise RuntimeError("Every published EatHub capability must have one disclosure purpose.")
    return registry


def build_eathub_mcp_oauth_scope_policy() -> OAuthScopePolicy:
    """Keep OAuth scopes distinct from the capability's independent EatHub RBAC."""
    requirements = []
    for policy in (
        build_business_onboarding_oauth_scope_policy(),
        build_business_profile_oauth_scope_policy(),
        build_invitation_oauth_scope_policy(),
        build_business_menu_mutation_oauth_scope_policy(),
        build_restaurant_member_orders_oauth_scope_policy(),
    ):
        # OAuthScopePolicy intentionally exposes authorization, not mutable policy
        # internals. The unified map is therefore declared explicitly below.
        del policy

    requirements.extend((
        OAuthScopeRequirement("businesses.create", frozenset({"business:create"})),
        OAuthScopeRequirement("businesses.get_profile", frozenset({"eathub:mcp:read"})),
        OAuthScopeRequirement("invitations.list_mine", frozenset({"invitation:read"})),
        OAuthScopeRequirement("invitations.accept", frozenset({"invitation:write"})),
        OAuthScopeRequirement("invitations.decline", frozenset({"invitation:write"})),
        OAuthScopeRequirement("invitations.create", frozenset({"invitation:write"})),
        OAuthScopeRequirement("invitations.revoke", frozenset({"invitation:write"})),
    ))
    requirements.extend(
        OAuthScopeRequirement(capability_id, frozenset({"menu:write"}))
        for capability_id in BUSINESS_MENU_MUTATION_PUBLICATION_ALLOWLIST
    )
    requirements.extend(
        OAuthScopeRequirement(
            capability_id,
            frozenset({"eathub:orders:read"})
            if capability_id in {"orders.list", "orders.get"}
            else frozenset({"eathub:orders:write"}),
        )
        for capability_id in RESTAURANT_MEMBER_ORDERS_PUBLICATION_ALLOWLIST
    )
    return OAuthScopePolicy(tuple(requirements))


def build_eathub_mcp_capability_adapter(
    *,
    token_validator,
    principal_resolver,
    expected_issuer: str,
    expected_audience: str,
    allowed_client_ids: frozenset[str],
    confirmation_public_base_url: str,
    rate_limiter,
):
    """Build one member-facing adapter with per-capability disclosure and scopes."""
    if not confirmation_public_base_url:
        raise ValueError("A trusted HTTPS confirmation base URL is required.")
    if rate_limiter is None:
        raise ValueError("An explicit durable MCP rate limiter is required.")
    coordinator = ConfirmationCoordinator(public_base_url=confirmation_public_base_url)
    registry = build_eathub_mcp_registry()
    return build_django_mcp_capability_adapter(
        registry=registry,
        token_validator=token_validator,
        principal_resolver=principal_resolver,
        expected_issuer=expected_issuer,
        expected_audience=expected_audience,
        allowed_client_ids=allowed_client_ids,
        # The context factory selects the exact purpose from the static map below.
        disclosure_purpose="eathub_unified_restaurant_management",
        oauth_scope_policy=build_eathub_mcp_oauth_scope_policy(),
        publication_allowlist=EATHUB_MCP_PUBLICATION_ALLOWLIST,
        rate_limiter=rate_limiter,
        confirmation_coordinator=coordinator,
        disclosure_purposes_by_capability=EATHUB_MCP_DISCLOSURE_PURPOSES,
    )
