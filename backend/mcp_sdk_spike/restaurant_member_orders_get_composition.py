"""Restaurant-member MCP capability composition helpers."""
from __future__ import annotations

from mcp_sdk_spike.django_adapter_composition import (
    build_django_mcp_capability_adapter,
)
from products.capabilities.orders_get import (
    build_restaurant_member_order_detail_registry,
)

RESTAURANT_MEMBER_ORDERS_GET_PUBLICATION_ALLOWLIST = {
    "orders.get": ("orders.get", "1.0.0"),
}


def build_restaurant_member_orders_get_mcp_adapter(
    *,
    token_validator,
    principal_resolver,
    expected_issuer: str,
    expected_audience: str,
    allowed_client_ids: frozenset[str],
    oauth_scope_policy,
    rate_limiter=None,
):
    """Compose the single restaurant-member orders.get read tool.

    The caller supplies the reviewed auth boundary and OAuth scope policy.
    This helper does not mount routes or activate production traffic.
    """
    return build_django_mcp_capability_adapter(
        registry=build_restaurant_member_order_detail_registry(),
        token_validator=token_validator,
        principal_resolver=principal_resolver,
        expected_issuer=expected_issuer,
        expected_audience=expected_audience,
        allowed_client_ids=allowed_client_ids,
        disclosure_purpose="restaurant_order_management",
        oauth_scope_policy=oauth_scope_policy,
        publication_allowlist=RESTAURANT_MEMBER_ORDERS_GET_PUBLICATION_ALLOWLIST,
        rate_limiter=rate_limiter,
    )
