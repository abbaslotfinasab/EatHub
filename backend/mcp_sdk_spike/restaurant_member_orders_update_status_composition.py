"""Restaurant-member MCP composition for the order status write capability."""
from __future__ import annotations

from mcp_sdk_spike.django_adapter_composition import (
    build_django_mcp_capability_adapter,
)
from products.capabilities.orders_update_status import (
    build_restaurant_member_order_status_update_registry,
)

RESTAURANT_MEMBER_ORDERS_UPDATE_STATUS_PUBLICATION_ALLOWLIST = {
    "orders.update_status": ("orders.update_status", "1.0.0"),
}


def build_restaurant_member_orders_update_status_mcp_adapter(
    *,
    token_validator,
    principal_resolver,
    expected_issuer: str,
    expected_audience: str,
    allowed_client_ids: frozenset[str],
    oauth_scope_policy,
    rate_limiter=None,
    confirmation_coordinator=None,
):
    """Compose the isolated capability; this does not mount or enable routes."""
    return build_django_mcp_capability_adapter(
        registry=build_restaurant_member_order_status_update_registry(),
        token_validator=token_validator,
        principal_resolver=principal_resolver,
        expected_issuer=expected_issuer,
        expected_audience=expected_audience,
        allowed_client_ids=allowed_client_ids,
        disclosure_purpose="restaurant_order_management",
        oauth_scope_policy=oauth_scope_policy,
        publication_allowlist=RESTAURANT_MEMBER_ORDERS_UPDATE_STATUS_PUBLICATION_ALLOWLIST,
        rate_limiter=rate_limiter,
        confirmation_coordinator=confirmation_coordinator,
    )
