"""Restaurant-member MCP composition for restaurant-side order creation."""
from __future__ import annotations

from mcp_sdk_spike.django_adapter_composition import build_django_mcp_capability_adapter
from products.capabilities.orders_create import build_restaurant_member_order_create_registry

RESTAURANT_MEMBER_ORDERS_CREATE_PUBLICATION_ALLOWLIST = {
    "orders.create_for_business": ("orders.create_for_business", "1.0.0"),
}


def build_restaurant_member_orders_create_mcp_adapter(
    *, token_validator, principal_resolver, expected_issuer: str,
    expected_audience: str, allowed_client_ids: frozenset[str],
    oauth_scope_policy, rate_limiter=None,
):
    """Compose the confirmed order-create tool without mounting transport routes."""
    return build_django_mcp_capability_adapter(
        registry=build_restaurant_member_order_create_registry(),
        token_validator=token_validator,
        principal_resolver=principal_resolver,
        expected_issuer=expected_issuer,
        expected_audience=expected_audience,
        allowed_client_ids=allowed_client_ids,
        disclosure_purpose="restaurant_order_management",
        oauth_scope_policy=oauth_scope_policy,
        publication_allowlist=RESTAURANT_MEMBER_ORDERS_CREATE_PUBLICATION_ALLOWLIST,
        rate_limiter=rate_limiter,
    )
