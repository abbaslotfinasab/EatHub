"""Production MCP SDK composition root (transport remains opt-in).

This is the single assembly point for the trusted MCP adapter and official
Streamable HTTP SDK app. It accepts only already-constructed, trusted
infrastructure: issuer validators, the Member principal resolver, canonical
capability registry/dispatcher, and the explicit OAuth scope policy.

No routes are mounted here, no credentials are loaded, and no feature flag is
changed. The caller must pass the returned ASGI app to
mcp_runtime.asgi.build_feature_gated_asgi from an explicitly reviewed
deployment composition. The trust-chain implementation and provider-neutral contracts live in
mcp_runtime; the SDK spike package is not imported by this composition root.
"""
from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Callable

from capabilities.dispatcher import CapabilityDispatcher
from capabilities.registry import CapabilityRegistry
from mcp_runtime.config import McpRuntimeConfig
from capabilities.schema_validation import SchemaValidator
from mcp_runtime.sdk_app import build_mcp_sdk_asgi_app
from mcp_runtime.trust_composition import build_configured_mcp_capability_adapter
from mcp_runtime.principal_context import McpPrincipalContextResolver
from mcp_runtime.token_validation_contract import OAuthScopePolicy


def build_guest_menu_production_mcp_sdk_asgi_app(
    *,
    runtime_config: McpRuntimeConfig,
    validators_by_issuer: Mapping[str, Any],
    guest_issuers: frozenset[str],
    principal_resolver: McpPrincipalContextResolver,
    schema_validator: SchemaValidator,
    oauth_scope_policy: OAuthScopePolicy,
    dot_activity_checker: Any | None = None,
    session_lookup: Any | None = None,
    server_factory: Callable[[Any], Any] | None = None,
) -> Any:
    """Build the first production-shaped, guest-menu-only MCP composition.

    Unlike the lower-level injectable factory, this function constructs the
    canonical guest menu registry and the Django Dispatcher with its durable
    audit/idempotency adapters, Redis limiter, atomic unit of work, and
    TableSession invocation guard. It never mounts routes or enables traffic.
    """
    if (
        not isinstance(runtime_config, McpRuntimeConfig)
        or runtime_config.enabled is not True
        or runtime_config.disclosure_purpose != "customer_menu_browsing"
    ):
        raise ValueError(
            "An enabled runtime config with customer_menu_browsing purpose is required."
        )

    from django.conf import settings

    configured_redis_url = getattr(settings, "CAPABILITY_RATE_LIMIT_REDIS_URL", None)
    if configured_redis_url != runtime_config.rate_limit_redis_url:
        raise ValueError("The Django Redis rate-limit URL must exactly match the validated MCP runtime configuration.")
    policies = getattr(settings, "CAPABILITY_RATE_LIMIT_POLICIES", None)
    if not isinstance(policies, Mapping) or not policies:
        raise ValueError("Explicit per-capability Redis rate-limit policies are required.")

    from capabilities.django_composition import build_django_capability_dispatcher
    from products.capabilities.menu_search import build_guest_menu_capability_registry

    registry = build_guest_menu_capability_registry()
    dispatcher = build_django_capability_dispatcher(
        registry=registry,
        validator=schema_validator,
    )
    if dispatcher.registry is not registry:
        raise ValueError("The production Dispatcher must use the exact canonical guest menu registry.")

    return build_production_mcp_sdk_asgi_app(
        runtime_config=runtime_config,
        validators_by_issuer=validators_by_issuer,
        guest_issuers=guest_issuers,
        principal_resolver=principal_resolver,
        registry=registry,
        dispatcher=dispatcher,
        schema_validator=schema_validator,
        oauth_scope_policy=oauth_scope_policy,
        publication_allowlist={
            "menu.search_items": ("menu.search_items", "1.0.0"),
        },
        dot_activity_checker=dot_activity_checker,
        session_lookup=session_lookup,
        server_factory=server_factory,
    )


def build_production_mcp_sdk_asgi_app(
    *,
    runtime_config: McpRuntimeConfig,
    validators_by_issuer: Mapping[str, Any],
    guest_issuers: frozenset[str],
    principal_resolver: McpPrincipalContextResolver,
    registry: CapabilityRegistry,
    dispatcher: CapabilityDispatcher,
    schema_validator: SchemaValidator,
    oauth_scope_policy: OAuthScopePolicy,
    publication_allowlist: Mapping[str, tuple[str, str]],
    dot_activity_checker: Any | None = None,
    session_lookup: Any | None = None,
    server_factory: Callable[[Any], Any] | None = None,
    confirmation_coordinator: Any | None = None,
) -> Any:
    """Build the authenticated SDK ASGI app from explicit production inputs.

    This function is intentionally not called by EatHub.asgi yet. It refuses
    disabled or incomplete configuration and never provides fallback auth,
    rate-limiting, audit, idempotency, or TableSession infrastructure.
    """
    if not isinstance(runtime_config, McpRuntimeConfig) or runtime_config.enabled is not True:
        raise ValueError("An explicitly enabled MCP runtime configuration is required.")
    if not isinstance(registry, CapabilityRegistry):
        raise TypeError("The canonical CapabilityRegistry is required.")
    if not isinstance(dispatcher, CapabilityDispatcher):
        raise TypeError("The canonical CapabilityDispatcher is required.")
    if dispatcher.registry is not registry:
        raise ValueError("The MCP adapter and Dispatcher must share the exact registry.")
    if not callable(getattr(schema_validator, "validate", None)):
        raise TypeError("The canonical schema validator is required.")
    if not isinstance(oauth_scope_policy, OAuthScopePolicy):
        raise TypeError("An explicit OAuth scope policy is required.")
    if not isinstance(publication_allowlist, Mapping) or not publication_allowlist:
        raise ValueError("An explicit non-empty MCP publication allow-list is required.")

    adapter = build_configured_mcp_capability_adapter(
        runtime_config=runtime_config,
        validators_by_issuer=validators_by_issuer,
        guest_issuers=guest_issuers,
        principal_resolver=principal_resolver,
        registry=registry,
        dispatcher=dispatcher,
        schema_validator=schema_validator,
        oauth_scope_policy=oauth_scope_policy,
        publication_allowlist=publication_allowlist,
        dot_activity_checker=dot_activity_checker,
        session_lookup=session_lookup,
        confirmation_coordinator=confirmation_coordinator,
    )
    return build_mcp_sdk_asgi_app(
        capability_adapter=adapter,
        path=runtime_config.path,
        server_factory=server_factory,
    )


RESTAURANT_MEMBER_ORDERS_UPDATE_STATUS_PUBLICATION_ALLOWLIST = {
    "orders.update_status": ("orders.update_status", "1.0.0"),
}


def build_restaurant_member_orders_update_status_production_mcp_sdk_asgi_app(
    *,
    runtime_config: McpRuntimeConfig,
    validators_by_issuer: Mapping[str, Any],
    guest_issuers: frozenset[str],
    principal_resolver: McpPrincipalContextResolver,
    schema_validator: SchemaValidator,
    oauth_scope_policy: OAuthScopePolicy,
    confirmation_coordinator: Any,
    dot_activity_checker: Any | None = None,
    session_lookup: Any | None = None,
    server_factory: Callable[[Any], Any] | None = None,
) -> Any:
    """Build the production trust/runtime composition for the confirmed order write.

    This composes the canonical Restaurant Member capability and Django-backed
    dispatcher. It does not mount routes, enable traffic, or apply migrations.
    A trusted EatHub HTTPS confirmation coordinator is mandatory.
    """
    if confirmation_coordinator is None:
        raise ValueError("An explicit EatHub confirmation coordinator is required.")
    if (
        not isinstance(runtime_config, McpRuntimeConfig)
        or runtime_config.enabled is not True
        or runtime_config.disclosure_purpose != "restaurant_order_management"
    ):
        raise ValueError("An enabled runtime config with restaurant_order_management purpose is required.")

    from django.conf import settings

    if getattr(settings, "CAPABILITY_RATE_LIMIT_REDIS_URL", None) != runtime_config.rate_limit_redis_url:
        raise ValueError("The Django Redis rate-limit URL must exactly match the validated MCP runtime configuration.")
    policies = getattr(settings, "CAPABILITY_RATE_LIMIT_POLICIES", None)
    if not isinstance(policies, Mapping) or "restaurant_order_mutation" not in policies:
        raise ValueError("An explicit restaurant_order_mutation rate-limit policy is required.")

    from capabilities.django_composition import build_django_capability_dispatcher
    from products.capabilities.orders_update_status import build_restaurant_member_order_status_update_registry

    registry = build_restaurant_member_order_status_update_registry()
    dispatcher = build_django_capability_dispatcher(
        registry=registry,
        validator=schema_validator,
    )
    if dispatcher.registry is not registry:
        raise ValueError("The production Dispatcher must use the exact restaurant order-status registry.")

    return build_production_mcp_sdk_asgi_app(
        runtime_config=runtime_config,
        validators_by_issuer=validators_by_issuer,
        guest_issuers=guest_issuers,
        principal_resolver=principal_resolver,
        registry=registry,
        dispatcher=dispatcher,
        schema_validator=schema_validator,
        oauth_scope_policy=oauth_scope_policy,
        publication_allowlist=RESTAURANT_MEMBER_ORDERS_UPDATE_STATUS_PUBLICATION_ALLOWLIST,
        dot_activity_checker=dot_activity_checker,
        session_lookup=session_lookup,
        server_factory=server_factory,
        confirmation_coordinator=confirmation_coordinator,
    )


CUSTOMER_CART_PUBLICATION_ALLOWLIST = {
    "menu.search_items": ("menu.search_items", "1.0.0"),
    "cart.create_draft": ("cart.create_draft", "1.0.0"),
    "cart.update": ("cart.update", "1.0.0"),
}


def build_customer_cart_production_mcp_sdk_asgi_app(
    *,
    runtime_config: McpRuntimeConfig,
    validators_by_issuer: Mapping[str, Any],
    guest_issuers: frozenset[str],
    principal_resolver: McpPrincipalContextResolver,
    schema_validator: SchemaValidator,
    oauth_scope_policy: OAuthScopePolicy,
    dot_activity_checker: Any | None = None,
    session_lookup: Any | None = None,
    server_factory: Callable[[Any], Any] | None = None,
) -> Any:
    """Build the guest TableSession menu + cart MCP composition without mounting it.

    Guest access tokens remain read-only by default. Cart mutation is separately
    gated by the explicit eathub:cart:write OAuth scope and the canonical
    guest_write_mode / TableSession lifecycle guard in the Dispatcher.
    """
    if (
        not isinstance(runtime_config, McpRuntimeConfig)
        or runtime_config.enabled is not True
        or runtime_config.disclosure_purpose != "customer_cart_management"
    ):
        raise ValueError(
            "An enabled runtime config with customer_cart_management purpose is required."
        )

    from mcp_runtime.guest_issuance import GUEST_CART_WRITE_SCOPE, GUEST_MENU_SCOPE
    from mcp_runtime.token_validation_contract import OAuthScopeDeniedError

    # A guest cart token must carry the separate opt-in write scope. The scope
    # policy is checked here so an empty/incomplete policy cannot publish tools.
    try:
        oauth_scope_policy.authorize(
            capability_id="menu.search_items",
            granted_scopes=frozenset({GUEST_MENU_SCOPE}),
        )
        for capability_id in ("cart.create_draft", "cart.update"):
            oauth_scope_policy.authorize(
                capability_id=capability_id,
                granted_scopes=frozenset({GUEST_MENU_SCOPE, GUEST_CART_WRITE_SCOPE}),
            )
    except OAuthScopeDeniedError as error:
        raise ValueError(
            "Explicit menu-search and guest cart-write OAuth scope policies are required."
        ) from error

    from django.conf import settings

    configured_redis_url = getattr(settings, "CAPABILITY_RATE_LIMIT_REDIS_URL", None)
    if configured_redis_url != runtime_config.rate_limit_redis_url:
        raise ValueError(
            "The Django Redis rate-limit URL must exactly match the validated MCP runtime configuration."
        )
    policies = getattr(settings, "CAPABILITY_RATE_LIMIT_POLICIES", None)
    required_rate_classes = {"guest_menu_search", "guest_cart_write"}
    if not isinstance(policies, Mapping) or not required_rate_classes.issubset(policies):
        raise ValueError(
            "Explicit guest_menu_search and guest_cart_write Redis rate-limit policies are required."
        )

    from capabilities.django_composition import build_django_capability_dispatcher
    from products.capabilities.cart_draft import build_customer_table_session_capability_registry

    registry = build_customer_table_session_capability_registry()
    dispatcher = build_django_capability_dispatcher(
        registry=registry,
        validator=schema_validator,
    )
    if dispatcher.registry is not registry:
        raise ValueError(
            "The production Dispatcher must use the exact customer cart capability registry."
        )

    return build_production_mcp_sdk_asgi_app(
        runtime_config=runtime_config,
        validators_by_issuer=validators_by_issuer,
        guest_issuers=guest_issuers,
        principal_resolver=principal_resolver,
        registry=registry,
        dispatcher=dispatcher,
        schema_validator=schema_validator,
        oauth_scope_policy=oauth_scope_policy,
        publication_allowlist=CUSTOMER_CART_PUBLICATION_ALLOWLIST,
        dot_activity_checker=dot_activity_checker,
        session_lookup=session_lookup,
        server_factory=server_factory,
    )
