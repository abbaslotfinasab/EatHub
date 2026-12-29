"""MCP composition for confirmed actual restaurant-order inventory consumption."""
from __future__ import annotations

from capabilities.confirmation_coordinator import ConfirmationCoordinator
from mcp_sdk_spike.django_adapter_composition import build_django_mcp_capability_adapter
from products.capabilities.orders_actual_consumption import build_restaurant_member_actual_consumption_registry


RESTAURANT_MEMBER_ACTUAL_CONSUMPTION_PUBLICATION_ALLOWLIST = {
    "orders.record_actual_consumption": ("orders.record_actual_consumption", "1.0.0"),
}


def build_restaurant_member_actual_consumption_mcp_adapter(
    *,
    token_validator,
    principal_resolver,
    expected_issuer: str,
    expected_audience: str,
    allowed_client_ids: frozenset[str],
    oauth_scope_policy,
    confirmation_public_base_url: str,
    rate_limiter=None,
):
    coordinator = ConfirmationCoordinator(public_base_url=confirmation_public_base_url)
    return build_django_mcp_capability_adapter(
        registry=build_restaurant_member_actual_consumption_registry(),
        token_validator=token_validator,
        principal_resolver=principal_resolver,
        expected_issuer=expected_issuer,
        expected_audience=expected_audience,
        allowed_client_ids=allowed_client_ids,
        disclosure_purpose="restaurant_order_management",
        oauth_scope_policy=oauth_scope_policy,
        publication_allowlist=RESTAURANT_MEMBER_ACTUAL_CONSUMPTION_PUBLICATION_ALLOWLIST,
        rate_limiter=rate_limiter,
        confirmation_coordinator=coordinator,
    )
