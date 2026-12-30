"""Unified restaurant-member MCP composition for the complete order workflow.

This composes the existing capability contracts into one explicitly allow-listed
MCP adapter. It does not mount an HTTP route, provision OAuth clients, or enable
Staging/Production traffic.
"""
from __future__ import annotations

from capabilities.confirmation_coordinator import ConfirmationCoordinator
from capabilities.registry import CapabilityRegistry
from capabilities.types import Effect
from mcp_sdk_spike.django_adapter_composition import (
    build_django_mcp_capability_adapter,
)
from capabilities.token_validation_contract import (
    OAuthScopePolicy,
    OAuthScopeRequirement,
)
from products.capabilities.orders_list import (
    build_restaurant_member_orders_capability_registry,
)
from products.capabilities.orders_get import (
    build_restaurant_member_order_detail_registry,
)
from products.capabilities.orders_create import (
    build_restaurant_member_order_create_registry,
)
from products.capabilities.orders_update import (
    build_restaurant_member_order_update_registry,
)
from products.capabilities.orders_update_status import (
    build_restaurant_member_order_status_update_registry,
)
from products.capabilities.orders_actual_consumption import (
    build_restaurant_member_actual_consumption_registry,
)
from products.capabilities.orders_record_payment import (
    build_restaurant_member_record_payment_registry,
)
from products.capabilities.orders_cancel import (
    build_restaurant_member_order_cancel_registry,
)
from products.capabilities.orders_refund import (
    build_restaurant_member_order_refund_registry,
)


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


def build_restaurant_member_orders_registry() -> CapabilityRegistry:
    """Combine the nine individually reviewed order capabilities without widening them."""
    builders = (
        build_restaurant_member_orders_capability_registry,
        build_restaurant_member_order_detail_registry,
        build_restaurant_member_order_create_registry,
        build_restaurant_member_order_update_registry,
        build_restaurant_member_order_status_update_registry,
        build_restaurant_member_actual_consumption_registry,
        build_restaurant_member_record_payment_registry,
        build_restaurant_member_order_cancel_registry,
        build_restaurant_member_order_refund_registry,
    )
    registry = CapabilityRegistry()
    for build_registry in builders:
        for definition in build_registry().definitions():
            registry.register(definition)

    actual = {
        (definition.capability_id, definition.version)
        for definition in registry.definitions()
    }
    expected = set(RESTAURANT_MEMBER_ORDERS_PUBLICATION_ALLOWLIST.values())
    if actual != expected:
        raise RuntimeError(
            "The unified restaurant-orders registry does not match its exact publication allow-list."
        )
    return registry


def build_restaurant_member_orders_oauth_scope_policy() -> OAuthScopePolicy:
    """Use two explicit OAuth scopes; EatHub RBAC remains the independent permission gate."""
    requirements = []
    for capability_id, (published_id, _version) in RESTAURANT_MEMBER_ORDERS_PUBLICATION_ALLOWLIST.items():
        required = (
            frozenset({"eathub:orders:read"})
            if capability_id in {"orders.list", "orders.get"}
            else frozenset({"eathub:orders:write"})
        )
        requirements.append(
            OAuthScopeRequirement(
                capability_id=published_id,
                required_scopes=required,
            )
        )
    return OAuthScopePolicy(tuple(requirements))


def build_restaurant_member_orders_mcp_adapter(
    *,
    token_validator,
    principal_resolver,
    expected_issuer: str,
    expected_audience: str,
    allowed_client_ids: frozenset[str],
    confirmation_public_base_url: str,
    rate_limiter=None,
):
    """Build one MCP adapter that publishes all nine restaurant order tools.

    A single confirmation coordinator is shared by confirmation-gated writes.
    The caller must provide reviewed authentication dependencies, a trusted
    HTTPS confirmation base URL and a durable rate limiter. No transport route
    or production OAuth configuration is created here.
    """
    coordinator = ConfirmationCoordinator(
        public_base_url=confirmation_public_base_url,
    )
    return build_django_mcp_capability_adapter(
        registry=build_restaurant_member_orders_registry(),
        token_validator=token_validator,
        principal_resolver=principal_resolver,
        expected_issuer=expected_issuer,
        expected_audience=expected_audience,
        allowed_client_ids=allowed_client_ids,
        disclosure_purpose="restaurant_order_management",
        oauth_scope_policy=build_restaurant_member_orders_oauth_scope_policy(),
        publication_allowlist=RESTAURANT_MEMBER_ORDERS_PUBLICATION_ALLOWLIST,
        rate_limiter=rate_limiter,
        confirmation_coordinator=coordinator,
    )
