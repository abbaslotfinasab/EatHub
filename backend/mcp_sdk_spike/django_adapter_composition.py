"""Explicit Django-backed MCP adapter composition with guest lifecycle protection.

This factory wires the dispatch guard and durable Django adapters. It does not
select an OAuth vendor, create guest tokens, mount an ASGI route, or enable
production traffic. Callers must provide a reviewed token validator, member
principal resolver, configured rate limiter and explicit publication allow-list.
"""
from __future__ import annotations

from collections.abc import Mapping

from capabilities.django_composition import build_django_capability_dispatcher
from capabilities.registry import CapabilityRegistry
from capabilities.schema_validation import JsonSchema202012Validator
from mcp_sdk_spike.capability_adapter import McpCapabilityAdapter
from mcp_sdk_spike.composition import build_trusted_mcp_context_factory
from mcp_sdk_spike.principal_context import McpPrincipalContextResolver
from mcp_sdk_spike.token_validation_contract import (
    OAuthAccessTokenValidator,
    OAuthScopePolicy,
)


def build_django_mcp_capability_adapter(
    *,
    registry: CapabilityRegistry,
    token_validator: OAuthAccessTokenValidator,
    principal_resolver: McpPrincipalContextResolver,
    expected_issuer: str,
    expected_audience: str,
    allowed_client_ids: frozenset[str],
    disclosure_purpose: str,
    oauth_scope_policy: OAuthScopePolicy,
    publication_allowlist: Mapping[str, tuple[str, str]],
    rate_limiter=None,
    confirmation_coordinator=None,
) -> McpCapabilityAdapter:
    """Compose the Django-backed adapter; never silently omit guest dispatch guard."""
    context_factory = build_trusted_mcp_context_factory(
        token_validator=token_validator,
        principal_resolver=principal_resolver,
        expected_issuer=expected_issuer,
        expected_audience=expected_audience,
        allowed_client_ids=allowed_client_ids,
        disclosure_purpose=disclosure_purpose,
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


GUEST_MENU_PUBLICATION_ALLOWLIST = {
    "menu.search_items": ("menu.search_items", "1.0.0"),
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


TAX_POLICY_LIFECYCLE_PUBLICATION_ALLOWLIST = {
    "tax_policy.prepare_lifecycle_confirmation": (
        "tax_policy.prepare_lifecycle_confirmation",
        "1.0.0",
    ),
    "tax_policy.execute_lifecycle_confirmation": (
        "tax_policy.execute_lifecycle_confirmation",
        "1.0.0",
    ),
}


def build_tax_policy_lifecycle_mcp_capability_adapter(
    *,
    token_validator: OAuthAccessTokenValidator,
    principal_resolver: McpPrincipalContextResolver,
    expected_issuer: str,
    expected_audience: str,
    allowed_client_ids: frozenset[str],
    oauth_scope_policy: OAuthScopePolicy,
    rate_limiter=None,
    confirmation_coordinator,
):
    """Compose the Tax Policy lifecycle MCP adapter for local/integration tests.

    This does not mount an ASGI route or enable production traffic. Callers must
    supply the reviewed OAuth scope map and durable confirmation coordinator.
    """
    from tax_policy.capabilities.lifecycle import (
        register_tax_policy_lifecycle_capabilities,
    )

    registry = register_tax_policy_lifecycle_capabilities()
    return build_django_mcp_capability_adapter(
        registry=registry,
        token_validator=token_validator,
        principal_resolver=principal_resolver,
        expected_issuer=expected_issuer,
        expected_audience=expected_audience,
        allowed_client_ids=allowed_client_ids,
        disclosure_purpose="restaurant_tax_policy_management",
        oauth_scope_policy=oauth_scope_policy,
        publication_allowlist=TAX_POLICY_LIFECYCLE_PUBLICATION_ALLOWLIST,
        rate_limiter=rate_limiter,
        confirmation_coordinator=confirmation_coordinator,
    )
