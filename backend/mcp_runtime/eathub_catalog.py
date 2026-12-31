"""Single EatHub MCP capability catalog and trust-domain composition.

This is the only catalog composition root for the implemented account,
business, membership, order-read and guest-menu capabilities. Domain modules
own handlers; this module owns the one registry, publication allow-list,
OAuth scope policy and per-capability trust-domain map.
"""
from __future__ import annotations

from dataclasses import dataclass
from types import MappingProxyType
from typing import Mapping

from accounts.capabilities.business_onboarding import (
    DISCLOSURE_PURPOSE as BUSINESS_ONBOARDING_PURPOSE,
    build_business_onboarding_capability_registry,
)
from accounts.capabilities.business_profile import (
    DISCLOSURE_PURPOSE as BUSINESS_PROFILE_PURPOSE,
    build_business_profile_capability_registry,
)
from accounts.capabilities.business_menu_mutations import (
    DISCLOSURE_PURPOSE as BUSINESS_MENU_PURPOSE,
    build_business_menu_mutation_capability_registry,
)
from accounts.capabilities.invitations import (
    DISCLOSURE_PURPOSE as INVITATIONS_PURPOSE,
    INVITATION_PUBLICATION_ALLOWLIST,
    LIST_VERSION as INVITATION_LIST_VERSION,
    VERSION as INVITATION_VERSION,
    build_invitation_capability_registry,
)
from capabilities.registry import CapabilityDefinition, CapabilityRegistry
from capabilities.types import Availability, ConfirmationMode
from mcp_runtime.guest_issuance import GUEST_MENU_SCOPE
from mcp_sdk_spike.token_validation_contract import (
    OAuthScopePolicy,
    OAuthScopeRequirement,
)
from mcp_sdk_spike.trust_domain_registry import (
    CapabilityTrustDomain,
    CapabilityTrustDomainRegistry,
)
from products.capabilities.menu_search import build_guest_menu_capability_registry
from products.capabilities.orders_get import build_restaurant_member_order_detail_registry
from products.capabilities.orders_create import build_restaurant_member_order_create_registry
from products.capabilities.orders_update import build_restaurant_member_order_update_registry
from products.capabilities.orders_actual_consumption import build_restaurant_member_actual_consumption_registry
from products.capabilities.orders_record_payment import build_restaurant_member_record_payment_registry
from products.capabilities.orders_cancel import build_restaurant_member_order_cancel_registry
from products.capabilities.orders_refund import build_restaurant_member_order_refund_registry
from products.capabilities.orders_list import build_restaurant_member_orders_capability_registry


@dataclass(frozen=True, slots=True)
class EatHubMcpCatalog:
    """One immutable publication and trust contract for the EatHub MCP server."""

    registry: CapabilityRegistry
    publication_allowlist: Mapping[str, tuple[str, str]]
    oauth_scope_policy: OAuthScopePolicy
    trust_domain_registry: CapabilityTrustDomainRegistry


def _merge_registry(target: CapabilityRegistry, source: CapabilityRegistry) -> None:
    for definition in source.definitions():
        target.register(definition)


def _domain_for(definition: CapabilityDefinition) -> str:
    capability_id = definition.capability_id
    if capability_id == "businesses.create":
        return BUSINESS_ONBOARDING_PURPOSE
    if capability_id == "businesses.get_profile":
        return BUSINESS_PROFILE_PURPOSE
    if capability_id.startswith("invitations."):
        return INVITATIONS_PURPOSE
    if capability_id.startswith("menus."):
        return BUSINESS_MENU_PURPOSE
    if capability_id.startswith("orders."):
        return "restaurant_order_management"
    if capability_id == "menu.search_items":
        return "customer_menu_browsing"
    raise ValueError(f"No server-owned MCP trust domain for {capability_id}.")


def _scope_for(definition: CapabilityDefinition) -> frozenset[str]:
    capability_id = definition.capability_id
    if capability_id == "businesses.create":
        return frozenset({"business:create"})
    if capability_id == "businesses.get_profile":
        return frozenset({"eathub:mcp:read"})
    if capability_id == "invitations.list_mine":
        return frozenset({"invitation:read"})
    if capability_id in {
        "invitations.accept", "invitations.decline",
        "invitations.create", "invitations.revoke",
    }:
        return frozenset({"invitation:write"})
    if capability_id in {"orders.list", "orders.get"}:
        return frozenset({"eathub:orders:read"})
    if capability_id == "menu.search_items":
        return frozenset({GUEST_MENU_SCOPE})
    if capability_id.startswith("menus."):
        return frozenset({"eathub:menu:write"})
    if capability_id in {
        "orders.create_for_business", "orders.update",
        "orders.record_actual_consumption", "orders.cancel",
    }:
        return frozenset({"eathub:orders:write"})
    if capability_id == "orders.record_payment":
        return frozenset({"eathub:orders:write", "eathub:payments:write"})
    if capability_id == "orders.refund":
        return frozenset({"eathub:payments:write"})
    raise ValueError(f"No explicit OAuth scope mapping for {capability_id}.")


def build_eathub_mcp_catalog(
    *,
    invitation_lifecycle=None,
    menu_repository=None,
    order_reader=None,
    order_detail_reader=None,
) -> EatHubMcpCatalog:
    """Build the one registry consumed by the unified MCP Dispatcher/adapter.

    All factories are optional test seams. Runtime identity, tenant and guest
    TableSession are still resolved exclusively from validated OAuth context.
    No endpoint, ASGI route, OAuth client or deployment flag is activated here.
    """
    registry = CapabilityRegistry()
    _merge_registry(registry, build_business_onboarding_capability_registry())
    _merge_registry(registry, build_business_profile_capability_registry())
    _merge_registry(
        registry,
        build_invitation_capability_registry(lifecycle=invitation_lifecycle),
    )
    _merge_registry(
        registry,
        build_restaurant_member_orders_capability_registry(reader=order_reader),
    )
    _merge_registry(
        registry,
        build_restaurant_member_order_detail_registry(
            get_order_detail=order_detail_reader,
        ),
    )
    _merge_registry(
        registry,
        build_guest_menu_capability_registry(repository=menu_repository),
    )
    # Write capabilities are published as confirmation requests, never executed
    # directly by the model. The adapter requires an explicit durable coordinator.
    _merge_registry(registry, build_business_menu_mutation_capability_registry())
    _merge_registry(registry, build_restaurant_member_order_create_registry())
    _merge_registry(registry, build_restaurant_member_order_update_registry())
    _merge_registry(registry, build_restaurant_member_actual_consumption_registry())
    _merge_registry(registry, build_restaurant_member_record_payment_registry())
    _merge_registry(registry, build_restaurant_member_order_cancel_registry())
    _merge_registry(registry, build_restaurant_member_order_refund_registry())

    definitions = registry.definitions()
    if not definitions:
        raise ValueError("The EatHub MCP catalog cannot be empty.")

    publication: dict[str, tuple[str, str]] = {}
    requirements: list[OAuthScopeRequirement] = []
    trust_domains: list[CapabilityTrustDomain] = []
    for definition in definitions:
        if definition.availability not in {Availability.IMPLEMENTED, Availability.CONFIRMATION_ONLY}:
            continue
        if definition.availability == Availability.CONFIRMATION_ONLY and (
            definition.effect.value != "write"
            or definition.confirmation != ConfirmationMode.EXPLICIT_USER
            or definition.preflight_handler is None
        ):
            raise ValueError(f"Confirmation-only capability is missing its safe approval contract: {definition.capability_id}.")
        capability_ref = (definition.capability_id, definition.version)
        if definition.capability_id in publication:
            raise ValueError("Duplicate canonical MCP tool name.")
        publication[definition.capability_id] = capability_ref
        requirements.append(OAuthScopeRequirement(
            capability_id=definition.capability_id,
            required_scopes=_scope_for(definition),
        ))
        trust_domains.append(CapabilityTrustDomain.from_definition(
            definition,
            disclosure_purpose=_domain_for(definition),
        ))

    expected_invitation_publication = {
        "invitations.list_mine": ("invitations.list_mine", INVITATION_LIST_VERSION),
        "invitations.accept": ("invitations.accept", INVITATION_VERSION),
        "invitations.decline": ("invitations.decline", INVITATION_VERSION),
        "invitations.create": ("invitations.create", INVITATION_VERSION),
        "invitations.revoke": ("invitations.revoke", INVITATION_VERSION),
    }
    if dict(INVITATION_PUBLICATION_ALLOWLIST) != expected_invitation_publication:
        raise ValueError("Invitation publication contracts changed; update the unified catalog explicitly.")

    return EatHubMcpCatalog(
        registry=registry,
        publication_allowlist=MappingProxyType(publication),
        oauth_scope_policy=OAuthScopePolicy(tuple(requirements)),
        trust_domain_registry=CapabilityTrustDomainRegistry(trust_domains),
    )



def build_eathub_mcp_asgi_app(
    *,
    runtime_config,
    validators_by_issuer,
    guest_issuers,
    principal_resolver,
    dispatcher_factory,
    schema_validator,
    dot_activity_checker,
    session_lookup,
    invitation_lifecycle=None,
    menu_repository=None,
    order_reader=None,
    order_detail_reader=None,
    server_factory=None,
    confirmation_coordinator=None,
):
    """The single public composition root for the authenticated EatHub MCP app.

    Infrastructure dependencies are injected by the host. The canonical
    catalog is built once, then its exact registry instance is passed to the
    Dispatcher factory and production adapter. No per-domain MCP servers,
    endpoints, OAuth clients or permissive infrastructure are created here.
    """
    from mcp_runtime.production_composition import build_production_mcp_asgi_app

    catalog = build_eathub_mcp_catalog(
        invitation_lifecycle=invitation_lifecycle,
        menu_repository=menu_repository,
        order_reader=order_reader,
        order_detail_reader=order_detail_reader,
    )
    dispatcher = dispatcher_factory(catalog.registry)
    return build_production_mcp_asgi_app(
        runtime_config=runtime_config,
        validators_by_issuer=validators_by_issuer,
        guest_issuers=guest_issuers,
        principal_resolver=principal_resolver,
        registry=catalog.registry,
        dispatcher=dispatcher,
        schema_validator=schema_validator,
        oauth_scope_policy=catalog.oauth_scope_policy,
        publication_allowlist=catalog.publication_allowlist,
        dot_activity_checker=dot_activity_checker,
        session_lookup=session_lookup,
        trust_domain_registry=catalog.trust_domain_registry,
        confirmation_coordinator=confirmation_coordinator,
        server_factory=server_factory,
    )
