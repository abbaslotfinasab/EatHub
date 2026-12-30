"""Explicit Django-backed MCP adapter composition with guest lifecycle protection.

This factory wires the dispatch guard and durable Django adapters. It does not
select an OAuth vendor, create guest tokens, mount an ASGI route, or enable
production traffic. Callers must provide a reviewed token validator, member
principal resolver, configured rate limiter and explicit publication allow-list.
"""
from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from capabilities.confirmation_coordinator import ConfirmationCoordinator

from capabilities.django_composition import build_django_capability_dispatcher
from capabilities.registry import CapabilityRegistry
from capabilities.schema_validation import JsonSchema202012Validator
from mcp_sdk_spike.capability_adapter import McpCapabilityAdapter
from mcp_sdk_spike.composition import build_trusted_mcp_context_factory
from mcp_sdk_spike.trust_domain_registry import CapabilityTrustDomainRegistry
from mcp_sdk_spike.principal_context import McpPrincipalContextResolver
from mcp_sdk_spike.token_validation_contract import (
    OAuthAccessTokenValidator,
    OAuthScopePolicy,
    OAuthScopeRequirement,
)


def build_django_mcp_capability_adapter(
    *,
    registry: CapabilityRegistry,
    token_validator: OAuthAccessTokenValidator,
    principal_resolver: McpPrincipalContextResolver,
    expected_issuer: str,
    expected_audience: str,
    allowed_client_ids: frozenset[str],
    disclosure_purpose: str | None = None,
    trust_domain_registry: CapabilityTrustDomainRegistry | None = None,
    oauth_scope_policy: OAuthScopePolicy,
    publication_allowlist: Mapping[str, tuple[str, str]],
    rate_limiter=None,
    confirmation_coordinator: ConfirmationCoordinator | None = None,
) -> McpCapabilityAdapter:
    """Compose the Django-backed adapter; never silently omit guest dispatch guard."""
    context_factory = build_trusted_mcp_context_factory(
        token_validator=token_validator,
        principal_resolver=principal_resolver,
        expected_issuer=expected_issuer,
        expected_audience=expected_audience,
        allowed_client_ids=allowed_client_ids,
        disclosure_purpose=disclosure_purpose,
        trust_domains=trust_domain_registry,
    )
    dispatcher = build_django_capability_dispatcher(
        registry=registry,
        rate_limiter=rate_limiter,
    )
    return McpCapabilityAdapter(
        registry=registry,
        dispatcher=dispatcher,
        context_factory=context_factory,
        schema_validator=JsonSchema202012Validator(),
        oauth_scope_policy=oauth_scope_policy,
        publication_allowlist=publication_allowlist,
        confirmation_coordinator=confirmation_coordinator,
    )


def build_invitation_oauth_scope_policy() -> OAuthScopePolicy:
    """Canonical OAuth scope mapping for EatHub invitation tools."""
    return OAuthScopePolicy((
        OAuthScopeRequirement(
            capability_id="invitations.list_mine",
            required_scopes=frozenset({"invitation:read"}),
        ),
        OAuthScopeRequirement(
            capability_id="invitations.accept",
            required_scopes=frozenset({"invitation:write"}),
        ),
        OAuthScopeRequirement(
            capability_id="invitations.decline",
            required_scopes=frozenset({"invitation:write"}),
        ),
        OAuthScopeRequirement(
            capability_id="invitations.create",
            required_scopes=frozenset({"invitation:write"}),
        ),
        OAuthScopeRequirement(
            capability_id="invitations.revoke",
            required_scopes=frozenset({"invitation:write"}),
        ),
    ))


def build_invitation_mcp_capability_adapter(
    *,
    token_validator: OAuthAccessTokenValidator,
    principal_resolver: McpPrincipalContextResolver,
    expected_issuer: str,
    expected_audience: str,
    allowed_client_ids: frozenset[str],
    oauth_scope_policy: OAuthScopePolicy | None = None,
    rate_limiter=None,
):
    """Compose the five account/business invitation tools without mounting HTTP.

    Uses the canonical invitation:read/write mapping unless a reviewed policy
    is explicitly injected. EatHub RBAC remains a separate gate.
    """
    from accounts.capabilities.invitations import (
        DISCLOSURE_PURPOSE,
        INVITATION_PUBLICATION_ALLOWLIST,
        build_invitation_capability_registry,
    )

    return build_django_mcp_capability_adapter(
        registry=build_invitation_capability_registry(),
        token_validator=token_validator,
        principal_resolver=principal_resolver,
        expected_issuer=expected_issuer,
        expected_audience=expected_audience,
        allowed_client_ids=allowed_client_ids,
        disclosure_purpose=DISCLOSURE_PURPOSE,
        oauth_scope_policy=oauth_scope_policy or build_invitation_oauth_scope_policy(),
        publication_allowlist=INVITATION_PUBLICATION_ALLOWLIST,
        rate_limiter=rate_limiter,
    )


GUEST_MENU_PUBLICATION_ALLOWLIST = {
    "menu.search_items": ("menu.search_items", "1.0.0"),
}

RESTAURANT_MEMBER_ORDERS_PUBLICATION_ALLOWLIST = {
    "orders.list": ("orders.list", "1.0.0"),
}


def build_guest_menu_mcp_capability_adapter(
    *,
    token_validator: OAuthAccessTokenValidator,
    principal_resolver: McpPrincipalContextResolver,
    expected_issuer: str,
    expected_audience: str,
    allowed_client_ids: frozenset[str],
    oauth_scope_policy: OAuthScopePolicy,
    rate_limiter=None,
):
    """Compose the single guest menu READ tool for an explicitly supplied auth boundary.

    This is a local/test composition convenience, not a production OAuth provider
    or ASGI route. The caller must still supply a reviewed token validator,
    principal resolver, OAuth scope policy and rate limiter configuration.
    """
    from products.capabilities.menu_search import build_guest_menu_capability_registry

    return build_django_mcp_capability_adapter(
        registry=build_guest_menu_capability_registry(),
        token_validator=token_validator,
        principal_resolver=principal_resolver,
        expected_issuer=expected_issuer,
        expected_audience=expected_audience,
        allowed_client_ids=allowed_client_ids,
        disclosure_purpose="customer_menu_browsing",
        oauth_scope_policy=oauth_scope_policy,
        publication_allowlist=GUEST_MENU_PUBLICATION_ALLOWLIST,
        rate_limiter=rate_limiter,
    )


def build_restaurant_member_orders_mcp_capability_adapter(
    *,
    token_validator: OAuthAccessTokenValidator,
    principal_resolver: McpPrincipalContextResolver,
    expected_issuer: str,
    expected_audience: str,
    allowed_client_ids: frozenset[str],
    rate_limiter=None,
):
    """Compose only the restaurant-member orders.list tool with a fixed OAuth scope."""
    from products.capabilities.orders_list import (
        build_restaurant_member_orders_capability_registry,
    )

    scope_policy = OAuthScopePolicy((
        OAuthScopeRequirement(
            capability_id="orders.list",
            required_scopes=frozenset({"eathub:orders:read"}),
        ),
    ))
    return build_django_mcp_capability_adapter(
        registry=build_restaurant_member_orders_capability_registry(),
        token_validator=token_validator,
        principal_resolver=principal_resolver,
        expected_issuer=expected_issuer,
        expected_audience=expected_audience,
        allowed_client_ids=allowed_client_ids,
        disclosure_purpose="restaurant_service",
        oauth_scope_policy=scope_policy,
        publication_allowlist=RESTAURANT_MEMBER_ORDERS_PUBLICATION_ALLOWLIST,
        rate_limiter=rate_limiter,
    )



RESTAURANT_MEMBER_ORDER_STATUS_PUBLICATION_ALLOWLIST = {
    "orders.update_status": ("orders.update_status", "1.0.0"),
}


def build_restaurant_member_order_status_update_mcp_capability_adapter(
    *,
    token_validator: OAuthAccessTokenValidator,
    principal_resolver: McpPrincipalContextResolver,
    expected_issuer: str,
    expected_audience: str,
    allowed_client_ids: frozenset[str],
    oauth_scope_policy: OAuthScopePolicy,
    confirmation_public_base_url: str,
    rate_limiter=None,
):
    """Compose the pending-confirmation order-status MCP tool for test/staging use.

    The capability is published only when a trusted HTTPS confirmation URL is
    explicitly configured. This does not mount an MCP HTTP route or provision
    production OAuth grants.
    """
    from products.capabilities.orders_update_status import (
        build_restaurant_member_order_status_update_registry,
    )

    from capabilities.confirmation_coordinator import ConfirmationCoordinator

    coordinator = ConfirmationCoordinator(
        public_base_url=confirmation_public_base_url,
    )
    return build_django_mcp_capability_adapter(
        registry=build_restaurant_member_order_status_update_registry(),
        token_validator=token_validator,
        principal_resolver=principal_resolver,
        expected_issuer=expected_issuer,
        expected_audience=expected_audience,
        allowed_client_ids=allowed_client_ids,
        disclosure_purpose="restaurant_order_management",
        oauth_scope_policy=oauth_scope_policy,
        publication_allowlist=RESTAURANT_MEMBER_ORDER_STATUS_PUBLICATION_ALLOWLIST,
        rate_limiter=rate_limiter,
        confirmation_coordinator=coordinator,
    )


RESTAURANT_MEMBER_ORDER_CANCEL_PUBLICATION_ALLOWLIST = {
    "orders.cancel": ("orders.cancel", "1.0.0"),
}


def build_restaurant_member_order_cancel_mcp_capability_adapter(
    *,
    token_validator: OAuthAccessTokenValidator,
    principal_resolver: McpPrincipalContextResolver,
    expected_issuer: str,
    expected_audience: str,
    allowed_client_ids: frozenset[str],
    oauth_scope_policy: OAuthScopePolicy,
    confirmation_public_base_url: str,
    rate_limiter=None,
):
    """Compose the dedicated unpaid-order cancellation tool for test/staging use."""
    from products.capabilities.orders_cancel import (
        build_restaurant_member_order_cancel_registry,
    )
    from capabilities.confirmation_coordinator import ConfirmationCoordinator

    coordinator = ConfirmationCoordinator(public_base_url=confirmation_public_base_url)
    return build_django_mcp_capability_adapter(
        registry=build_restaurant_member_order_cancel_registry(),
        token_validator=token_validator,
        principal_resolver=principal_resolver,
        expected_issuer=expected_issuer,
        expected_audience=expected_audience,
        allowed_client_ids=allowed_client_ids,
        disclosure_purpose="restaurant_order_management",
        oauth_scope_policy=oauth_scope_policy,
        publication_allowlist=RESTAURANT_MEMBER_ORDER_CANCEL_PUBLICATION_ALLOWLIST,
        rate_limiter=rate_limiter,
        confirmation_coordinator=coordinator,
    )


RESTAURANT_MEMBER_ORDER_REFUND_PUBLICATION_ALLOWLIST = {
    "orders.refund": ("orders.refund", "1.0.0"),
}


def build_restaurant_member_order_refund_mcp_capability_adapter(
    *,
    token_validator: OAuthAccessTokenValidator,
    principal_resolver: McpPrincipalContextResolver,
    expected_issuer: str,
    expected_audience: str,
    allowed_client_ids: frozenset[str],
    confirmation_public_base_url: str,
    rate_limiter=None,
):
    """Compose the full-refund capability for an explicitly configured MCP boundary."""
    from products.capabilities.orders_refund import (
        build_restaurant_member_order_refund_registry,
    )
    from capabilities.confirmation_coordinator import ConfirmationCoordinator

    scope_policy = OAuthScopePolicy((
        OAuthScopeRequirement(
            capability_id="orders.refund",
            required_scopes=frozenset({"eathub:orders:write"}),
        ),
    ))
    coordinator = ConfirmationCoordinator(
        public_base_url=confirmation_public_base_url,
    )
    return build_django_mcp_capability_adapter(
        registry=build_restaurant_member_order_refund_registry(),
        token_validator=token_validator,
        principal_resolver=principal_resolver,
        expected_issuer=expected_issuer,
        expected_audience=expected_audience,
        allowed_client_ids=allowed_client_ids,
        disclosure_purpose="restaurant_order_management",
        oauth_scope_policy=scope_policy,
        publication_allowlist=RESTAURANT_MEMBER_ORDER_REFUND_PUBLICATION_ALLOWLIST,
        rate_limiter=rate_limiter,
        confirmation_coordinator=coordinator,
    )
