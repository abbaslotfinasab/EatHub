"""Unified, capability-scoped EatHub MCP composition (local/test only).

One published catalog combines account onboarding, invitations, restaurant
orders and guest menu search. Trust domain, principal mode, tenant mode,
disclosure purpose and OAuth scope are selected per canonical capability.
This module does not mount HTTP, provision OAuth clients, or activate traffic.
"""
from __future__ import annotations

from collections.abc import Mapping

from capabilities.registry import CapabilityRegistry
from mcp_sdk_spike.trust_domain_registry import (
    CapabilityTrustDomain,
    CapabilityTrustDomainRegistry,
)
from mcp_sdk_spike.token_validation_contract import (
    OAuthScopePolicy,
    OAuthScopeRequirement,
)


BUSINESS_ONBOARDING_PUBLICATION_ALLOWLIST = {
    "businesses.create": ("businesses.create", "1.0.0"),
}
INVITATION_PUBLICATION_ALLOWLIST = {
    "invitations.list_mine": ("invitations.list_mine", "1.1.0"),
    "invitations.accept": ("invitations.accept", "1.0.0"),
    "invitations.decline": ("invitations.decline", "1.0.0"),
    "invitations.create": ("invitations.create", "1.0.0"),
    "invitations.revoke": ("invitations.revoke", "1.0.0"),
}
RESTAURANT_MEMBER_ORDERS_PUBLICATION_ALLOWLIST = {
    "orders.list": ("orders.list", "1.0.0"),
    "orders.get": ("orders.get", "1.0.0"),
    "orders.create_for_business": ("orders.create_for_business", "1.0.0"),
    "orders.update": ("orders.update", "1.0.0"),
    "orders.update_status": ("orders.update_status", "1.0.0"),
    "orders.record_actual_consumption": ("orders.record_actual_consumption", "1.0.0"),
    "orders.record_payment": ("orders.record_payment", "1.0.0"),
    "orders.cancel": ("orders.cancel", "1.0.0"),
    "orders.refund": ("orders.refund", "1.0.0"),
}
GUEST_MENU_PUBLICATION_ALLOWLIST = {
    "menu.search_items": ("menu.search_items", "1.0.0"),
}
UNIFIED_EATHUB_PUBLICATION_ALLOWLIST = {
    **BUSINESS_ONBOARDING_PUBLICATION_ALLOWLIST,
    **INVITATION_PUBLICATION_ALLOWLIST,
    **RESTAURANT_MEMBER_ORDERS_PUBLICATION_ALLOWLIST,
    **GUEST_MENU_PUBLICATION_ALLOWLIST,
}
DISCLOSURE_PURPOSE_BY_CAPABILITY = {
    "businesses.create": "business_onboarding",
    **{
        capability_id: "account_access_management"
        for capability_id, _ in INVITATION_PUBLICATION_ALLOWLIST.values()
    },
    **{
        capability_id: "restaurant_order_management"
        for capability_id, _ in RESTAURANT_MEMBER_ORDERS_PUBLICATION_ALLOWLIST.values()
    },
    "menu.search_items": "customer_menu_browsing",
}


def build_unified_eathub_capability_registry() -> CapabilityRegistry:
    """Combine the canonical registries without changing any capability contract."""
    from accounts.capabilities.business_onboarding import build_business_onboarding_capability_registry
    from accounts.capabilities.invitations import build_invitation_capability_registry
    from mcp_sdk_spike.restaurant_member_orders_composition import build_restaurant_member_orders_registry
    from products.capabilities.menu_search import build_guest_menu_capability_registry

    registry = CapabilityRegistry()
    builders = (
        build_business_onboarding_capability_registry,
        build_invitation_capability_registry,
        build_restaurant_member_orders_registry,
        build_guest_menu_capability_registry,
    )
    for build_registry in builders:
        for definition in build_registry().definitions():
            registry.register(definition)

    actual = {
        (definition.capability_id, definition.version)
        for definition in registry.definitions()
    }
    expected = set(UNIFIED_EATHUB_PUBLICATION_ALLOWLIST.values())
    if actual != expected:
        raise RuntimeError(
            "The unified EatHub registry does not match its exact publication allow-list."
        )
    return registry


def build_unified_eathub_trust_domain_registry(
    registry: CapabilityRegistry | None = None,
) -> CapabilityTrustDomainRegistry:
    """Bind each exact published contract to its server-owned trust domain."""
    canonical = registry or build_unified_eathub_capability_registry()
    descriptors = []
    for capability_id, version in UNIFIED_EATHUB_PUBLICATION_ALLOWLIST.values():
        definition = canonical.resolve(capability_id, version)
        purpose = DISCLOSURE_PURPOSE_BY_CAPABILITY.get(capability_id)
        if purpose is None:
            raise RuntimeError("A published capability has no explicit disclosure purpose.")
        descriptors.append(
            CapabilityTrustDomain.from_definition(
                definition,
                disclosure_purpose=purpose,
            )
        )
    trust_domains = CapabilityTrustDomainRegistry(tuple(descriptors))
    for definition in canonical.definitions():
        trust_domains.validate_definition(definition)
    return trust_domains


def build_unified_eathub_oauth_scope_policy() -> OAuthScopePolicy:
    """Combine OAuth grants; EatHub RBAC remains an independent authorization gate."""
    requirements = [
        OAuthScopeRequirement(
            capability_id="businesses.create",
            required_scopes=frozenset({"business:create"}),
        ),
        OAuthScopeRequirement(
            capability_id="invitations.list_mine",
            required_scopes=frozenset({"invitation:read"}),
        ),
        *[
            OAuthScopeRequirement(
                capability_id=capability_id,
                required_scopes=frozenset({"invitation:write"}),
            )
            for capability_id in (
                "invitations.accept",
                "invitations.decline",
                "invitations.create",
                "invitations.revoke",
            )
        ],
        *[
            OAuthScopeRequirement(
                capability_id=capability_id,
                required_scopes=(
                    frozenset({"eathub:orders:read"})
                    if capability_id in {"orders.list", "orders.get"}
                    else frozenset({"eathub:orders:write"})
                ),
            )
            for capability_id, _version in RESTAURANT_MEMBER_ORDERS_PUBLICATION_ALLOWLIST.values()
        ],
        OAuthScopeRequirement(
            capability_id="menu.search_items",
            required_scopes=frozenset({"eathub:menu:search"}),
        ),
    ]
    return OAuthScopePolicy(tuple(requirements))


def build_unified_eathub_mcp_capability_adapter(
    *,
    runtime_config,
    validators_by_issuer,
    guest_issuers: frozenset[str],
    principal_resolver,
    dispatcher,
    schema_validator,
    confirmation_public_base_url: str,
    rate_limiter=None,
    dot_activity_checker=None,
    session_lookup=None,
    registry: CapabilityRegistry | None = None,
):
    """Build the unified adapter over the production multi-issuer trust boundary.

    Member and guest issuers are explicitly classified and validated separately.
    The canonical dispatcher, registry, rate limiter, audit sink and guest
    invocation guard remain explicit dependencies. This factory does not create
    an ASGI application, mount a route, or provision OAuth clients or secrets.
    """
    from capabilities.confirmation_coordinator import ConfirmationCoordinator
    from mcp_sdk_spike.production_composition import build_configured_mcp_capability_adapter

    canonical = registry or build_unified_eathub_capability_registry()
    allowlist: Mapping[str, tuple[str, str]] = UNIFIED_EATHUB_PUBLICATION_ALLOWLIST
    expected = set(allowlist.values())
    actual = {
        (definition.capability_id, definition.version)
        for definition in canonical.definitions()
    }
    if actual != expected:
        raise ValueError("A supplied unified registry must match the exact publication contract.")

    trust_domains = build_unified_eathub_trust_domain_registry(canonical)
    coordinator = ConfirmationCoordinator(public_base_url=confirmation_public_base_url)
    return build_configured_mcp_capability_adapter(
        runtime_config=runtime_config,
        validators_by_issuer=validators_by_issuer,
        guest_issuers=guest_issuers,
        principal_resolver=principal_resolver,
        registry=canonical,
        dispatcher=dispatcher,
        schema_validator=schema_validator,
        oauth_scope_policy=build_unified_eathub_oauth_scope_policy(),
        publication_allowlist=allowlist,
        dot_activity_checker=dot_activity_checker,
        session_lookup=session_lookup,
        trust_domain_registry=trust_domains,
        confirmation_coordinator=coordinator,
    )
