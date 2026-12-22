from unittest.mock import Mock, patch

from django.test import override_settings
import unittest

from capabilities.dispatcher import CapabilityDispatcher
from capabilities.registry import CapabilityRegistry
from mcp_runtime.config import McpRuntimeConfig
from mcp_runtime import production_composition as composition
from mcp_runtime.principal_context import McpPrincipalContextResolver
from mcp_runtime.token_validation_contract import OAuthScopePolicy, OAuthScopeRequirement


def _dependencies():
    registry = Mock(spec=CapabilityRegistry)
    dispatcher = Mock(spec=CapabilityDispatcher)
    dispatcher.registry = registry
    principal_resolver = Mock(spec=McpPrincipalContextResolver)
    return registry, dispatcher, principal_resolver


def _config(*, enabled=True):
    return McpRuntimeConfig(enabled=enabled, path="/mcp/v1", issuer="https://auth.example.test", audience="https://api.example.test/mcp", allowed_client_ids=frozenset({"client-1"}), disclosure_purpose="customer_menu_browsing", rate_limit_redis_url="rediss://redis.example.test:6379/0")


class ProductionCompositionTests(unittest.TestCase):
    def test_production_composition_rejects_disabled_runtime(self):
        registry, dispatcher, principal_resolver = _dependencies()
        with self.assertRaisesRegex(ValueError, "explicitly enabled"):
            composition.build_production_mcp_sdk_asgi_app(runtime_config=_config(enabled=False), validators_by_issuer={"https://auth.example.test": object()}, guest_issuers=frozenset(), principal_resolver=principal_resolver, registry=registry, dispatcher=dispatcher, schema_validator=object(), oauth_scope_policy=OAuthScopePolicy(()), publication_allowlist={"menu.search_items@1.0.0": ("menu.search_items", "1.0.0")})

    def test_production_composition_requires_shared_registry(self):
        registry, dispatcher, principal_resolver = _dependencies()
        dispatcher.registry = Mock(spec=CapabilityRegistry)
        with self.assertRaisesRegex(ValueError, "share the exact registry"):
            composition.build_production_mcp_sdk_asgi_app(runtime_config=_config(), validators_by_issuer={"https://auth.example.test": object()}, guest_issuers=frozenset(), principal_resolver=principal_resolver, registry=registry, dispatcher=dispatcher, schema_validator=Mock(validate=Mock()), oauth_scope_policy=OAuthScopePolicy(()), publication_allowlist={"menu.search_items@1.0.0": ("menu.search_items", "1.0.0")})

    def test_production_composition_wires_trust_adapter_and_sdk_transport(self):
        registry, dispatcher, principal_resolver = _dependencies()
        adapter, sdk_app, validator = object(), object(), object()
        build_adapter, build_sdk_app = Mock(return_value=adapter), Mock(return_value=sdk_app)
        schema_validator, scope_policy = Mock(validate=Mock()), OAuthScopePolicy(())
        allowlist, server_factory = {"menu.search_items@1.0.0": ("menu.search_items", "1.0.0")}, Mock()
        with patch.object(composition, "build_configured_mcp_capability_adapter", build_adapter), patch.object(composition, "build_mcp_sdk_asgi_app", build_sdk_app):
            result = composition.build_production_mcp_sdk_asgi_app(runtime_config=_config(), validators_by_issuer={"https://auth.example.test": validator}, guest_issuers=frozenset(), principal_resolver=principal_resolver, registry=registry, dispatcher=dispatcher, schema_validator=schema_validator, oauth_scope_policy=scope_policy, publication_allowlist=allowlist, server_factory=server_factory)
        self.assertIs(result, sdk_app)
        build_adapter.assert_called_once_with(runtime_config=_config(), validators_by_issuer={"https://auth.example.test": validator}, guest_issuers=frozenset(), principal_resolver=principal_resolver, registry=registry, dispatcher=dispatcher, schema_validator=schema_validator, oauth_scope_policy=scope_policy, publication_allowlist=allowlist, dot_activity_checker=None, session_lookup=None, confirmation_coordinator=None)
        build_sdk_app.assert_called_once_with(capability_adapter=adapter, path="/mcp/v1", server_factory=server_factory)

class GuestMenuProductionCompositionTests(unittest.TestCase):
    @override_settings(
        CAPABILITY_RATE_LIMIT_REDIS_URL="rediss://redis.example.test:6379/0",
        CAPABILITY_RATE_LIMIT_POLICIES={"guest_menu_search": {"capacity": 20, "refill_per_second": 1}},
    )
    def test_guest_menu_factory_builds_durable_dispatcher_and_fixed_allowlist(self):
        registry = Mock(spec=CapabilityRegistry)
        dispatcher = Mock(spec=CapabilityDispatcher)
        dispatcher.registry = registry
        principal_resolver = Mock(spec=McpPrincipalContextResolver)
        schema_validator = Mock(validate=Mock())
        scope_policy = OAuthScopePolicy(())
        sentinel_app = object()
        build_registry = Mock(return_value=registry)
        build_dispatcher = Mock(return_value=dispatcher)
        with (
            patch("products.capabilities.menu_search.build_guest_menu_capability_registry", build_registry),
            patch("capabilities.django_composition.build_django_capability_dispatcher", build_dispatcher),
            patch.object(composition, "build_production_mcp_sdk_asgi_app", return_value=sentinel_app) as build_root,
        ):
            result = composition.build_guest_menu_production_mcp_sdk_asgi_app(
                runtime_config=_config(),
                validators_by_issuer={"https://auth.example.test": object()},
                guest_issuers=frozenset(),
                principal_resolver=principal_resolver,
                schema_validator=schema_validator,
                oauth_scope_policy=scope_policy,
            )
        self.assertIs(result, sentinel_app)
        build_registry.assert_called_once_with()
        build_dispatcher.assert_called_once_with(registry=registry, validator=schema_validator)
        kwargs = build_root.call_args.kwargs
        self.assertIs(kwargs["registry"], registry)
        self.assertIs(kwargs["dispatcher"], dispatcher)
        self.assertIs(kwargs["schema_validator"], schema_validator)
        self.assertEqual(
            kwargs["publication_allowlist"],
            {"menu.search_items": ("menu.search_items", "1.0.0")},
        )

    @override_settings(
        CAPABILITY_RATE_LIMIT_REDIS_URL="redis://different.example.test:6379/0",
        CAPABILITY_RATE_LIMIT_POLICIES={"guest_menu_search": {"capacity": 20, "refill_per_second": 1}},
    )
    def test_guest_menu_factory_rejects_non_menu_disclosure_purpose(self):
        with self.assertRaisesRegex(ValueError, "customer_menu_browsing"):
            composition.build_guest_menu_production_mcp_sdk_asgi_app(
                runtime_config=McpRuntimeConfig(
                    enabled=True,
                    path="/mcp/v1",
                    issuer="https://auth.example.test",
                    audience="https://api.example.test/mcp",
                    allowed_client_ids=frozenset({"client-1"}),
                    disclosure_purpose="restaurant_order_management",
                    rate_limit_redis_url="rediss://redis.example.test:6379/0",
                ),
                validators_by_issuer={"https://auth.example.test": object()},
                guest_issuers=frozenset(),
                principal_resolver=Mock(spec=McpPrincipalContextResolver),
                schema_validator=Mock(validate=Mock()),
                oauth_scope_policy=OAuthScopePolicy(()),
            )

    def test_guest_menu_factory_rejects_redis_url_mismatch(self):
        with self.assertRaisesRegex(ValueError, "exactly match"):
            composition.build_guest_menu_production_mcp_sdk_asgi_app(
                runtime_config=_config(),
                validators_by_issuer={"https://auth.example.test": object()},
                guest_issuers=frozenset(),
                principal_resolver=Mock(spec=McpPrincipalContextResolver),
                schema_validator=Mock(validate=Mock()),
                oauth_scope_policy=OAuthScopePolicy(()),
            )

    @override_settings(
        CAPABILITY_RATE_LIMIT_REDIS_URL="rediss://redis.example.test:6379/0",
        CAPABILITY_RATE_LIMIT_POLICIES={},
    )
    def test_guest_menu_factory_rejects_missing_rate_limit_policy(self):
        with self.assertRaisesRegex(ValueError, "per-capability"):
            composition.build_guest_menu_production_mcp_sdk_asgi_app(
                runtime_config=_config(),
                validators_by_issuer={"https://auth.example.test": object()},
                guest_issuers=frozenset(),
                principal_resolver=Mock(spec=McpPrincipalContextResolver),
                schema_validator=Mock(validate=Mock()),
                oauth_scope_policy=OAuthScopePolicy(()),
            )


class RestaurantOrderStatusProductionCompositionTests(unittest.TestCase):
    def _restaurant_config(self):
        return McpRuntimeConfig(
            enabled=True,
            path="/mcp/v1",
            issuer="https://auth.example.test",
            audience="https://api.example.test/mcp",
            allowed_client_ids=frozenset({"client-1"}),
            disclosure_purpose="restaurant_order_management",
            rate_limit_redis_url="rediss://redis.example.test:6379/0",
        )

    def test_order_status_factory_requires_explicit_confirmation_coordinator(self):
        with self.assertRaisesRegex(ValueError, "confirmation coordinator"):
            composition.build_restaurant_member_orders_update_status_production_mcp_sdk_asgi_app(
                runtime_config=self._restaurant_config(),
                validators_by_issuer={"https://auth.example.test": object()},
                guest_issuers=frozenset(),
                principal_resolver=Mock(spec=McpPrincipalContextResolver),
                schema_validator=Mock(validate=Mock()),
                oauth_scope_policy=OAuthScopePolicy(()),
                confirmation_coordinator=None,
            )

    @override_settings(
        CAPABILITY_RATE_LIMIT_REDIS_URL="rediss://redis.example.test:6379/0",
        CAPABILITY_RATE_LIMIT_POLICIES={"restaurant_order_mutation": {"capacity": 10, "refill_per_second": 0.5}},
    )
    def test_order_status_factory_wires_canonical_registry_dispatcher_and_coordinator(self):
        registry = Mock(spec=CapabilityRegistry)
        dispatcher = Mock(spec=CapabilityDispatcher)
        dispatcher.registry = registry
        coordinator = object()
        principal_resolver = Mock(spec=McpPrincipalContextResolver)
        schema_validator = Mock(validate=Mock())
        scope_policy = OAuthScopePolicy(())
        sentinel_app = object()
        with (
            patch("products.capabilities.orders_update_status.build_restaurant_member_order_status_update_registry", return_value=registry) as build_registry,
            patch("capabilities.django_composition.build_django_capability_dispatcher", return_value=dispatcher) as build_dispatcher,
            patch.object(composition, "build_production_mcp_sdk_asgi_app", return_value=sentinel_app) as build_root,
        ):
            result = composition.build_restaurant_member_orders_update_status_production_mcp_sdk_asgi_app(
                runtime_config=self._restaurant_config(),
                validators_by_issuer={"https://auth.example.test": object()},
                guest_issuers=frozenset(),
                principal_resolver=principal_resolver,
                schema_validator=schema_validator,
                oauth_scope_policy=scope_policy,
                confirmation_coordinator=coordinator,
            )
        self.assertIs(result, sentinel_app)
        build_registry.assert_called_once_with()
        build_dispatcher.assert_called_once_with(registry=registry, validator=schema_validator)
        kwargs = build_root.call_args.kwargs
        self.assertIs(kwargs["registry"], registry)
        self.assertIs(kwargs["dispatcher"], dispatcher)
        self.assertIs(kwargs["confirmation_coordinator"], coordinator)
        self.assertEqual(kwargs["publication_allowlist"], {
            "orders.update_status": ("orders.update_status", "1.0.0")
        })


class CustomerCartProductionCompositionTests(unittest.TestCase):
    def _cart_scope_policy(self):
        from mcp_runtime.guest_issuance import GUEST_CART_WRITE_SCOPE, GUEST_MENU_SCOPE
        return OAuthScopePolicy((
            OAuthScopeRequirement("menu.search_items", frozenset({GUEST_MENU_SCOPE})),
            OAuthScopeRequirement("cart.create_draft", frozenset({GUEST_CART_WRITE_SCOPE})),
            OAuthScopeRequirement("cart.update", frozenset({GUEST_CART_WRITE_SCOPE})),
        ))

    def _cart_config(self, *, purpose="customer_cart_management"):
        return McpRuntimeConfig(
            enabled=True,
            path="/mcp/v1",
            issuer="https://auth.example.test",
            audience="https://api.example.test/mcp",
            allowed_client_ids=frozenset({"guest-client-1"}),
            disclosure_purpose=purpose,
            rate_limit_redis_url="rediss://redis.example.test:6379/0",
        )

    def test_customer_cart_factory_fails_closed_without_explicit_write_scope_policy(self):
        with self.assertRaisesRegex(ValueError, "guest cart-write OAuth scope"):
            composition.build_customer_cart_production_mcp_sdk_asgi_app(
                runtime_config=self._cart_config(),
                validators_by_issuer={
                    "https://auth.example.test": object(),
                    "https://guest-auth.example.test": object(),
                },
                guest_issuers=frozenset({"https://guest-auth.example.test"}),
                principal_resolver=Mock(spec=McpPrincipalContextResolver),
                schema_validator=Mock(validate=Mock()),
                oauth_scope_policy=OAuthScopePolicy((
                    OAuthScopeRequirement(
                        "menu.search_items",
                        frozenset({"eathub:menu:search"}),
                    ),
                )),
            )

    @override_settings(
        CAPABILITY_RATE_LIMIT_REDIS_URL="rediss://redis.example.test:6379/0",
        CAPABILITY_RATE_LIMIT_POLICIES={
            "guest_menu_search": {"capacity": 30, "refill_per_second": 1},
            "guest_cart_write": {"capacity": 8, "refill_per_second": 0.2},
        },
    )
    def test_customer_cart_factory_wires_registry_dispatcher_and_fixed_allowlist(self):
        registry = Mock(spec=CapabilityRegistry)
        dispatcher = Mock(spec=CapabilityDispatcher)
        dispatcher.registry = registry
        principal_resolver = Mock(spec=McpPrincipalContextResolver)
        schema_validator = Mock(validate=Mock())
        scope_policy = self._cart_scope_policy()
        sentinel_app = object()
        with (
            patch("products.capabilities.cart_draft.build_customer_table_session_capability_registry", return_value=registry) as build_registry,
            patch("capabilities.django_composition.build_django_capability_dispatcher", return_value=dispatcher) as build_dispatcher,
            patch.object(composition, "build_production_mcp_sdk_asgi_app", return_value=sentinel_app) as build_root,
        ):
            result = composition.build_customer_cart_production_mcp_sdk_asgi_app(
                runtime_config=self._cart_config(),
                validators_by_issuer={
                    "https://auth.example.test": object(),
                    "https://guest-auth.example.test": object(),
                },
                guest_issuers=frozenset({"https://guest-auth.example.test"}),
                principal_resolver=principal_resolver,
                schema_validator=schema_validator,
                oauth_scope_policy=scope_policy,
            )
        self.assertIs(result, sentinel_app)
        build_registry.assert_called_once_with()
        build_dispatcher.assert_called_once_with(registry=registry, validator=schema_validator)
        kwargs = build_root.call_args.kwargs
        self.assertIs(kwargs["registry"], registry)
        self.assertIs(kwargs["dispatcher"], dispatcher)
        self.assertEqual(kwargs["publication_allowlist"], composition.CUSTOMER_CART_PUBLICATION_ALLOWLIST)
        self.assertEqual(
            kwargs["publication_allowlist"],
            {
                "menu.search_items": ("menu.search_items", "1.0.0"),
                "cart.create_draft": ("cart.create_draft", "1.0.0"),
                "cart.update": ("cart.update", "1.0.0"),
            },
        )

    @override_settings(
        CAPABILITY_RATE_LIMIT_REDIS_URL="rediss://redis.example.test:6379/0",
        CAPABILITY_RATE_LIMIT_POLICIES={
            "guest_menu_search": {"capacity": 30, "refill_per_second": 1},
        },
    )
    def test_customer_cart_factory_fails_closed_without_cart_write_rate_limit(self):
        with self.assertRaisesRegex(ValueError, "guest_menu_search and guest_cart_write"):
            composition.build_customer_cart_production_mcp_sdk_asgi_app(
                runtime_config=self._cart_config(),
                validators_by_issuer={
                    "https://auth.example.test": object(),
                    "https://guest-auth.example.test": object(),
                },
                guest_issuers=frozenset({"https://guest-auth.example.test"}),
                principal_resolver=Mock(spec=McpPrincipalContextResolver),
                schema_validator=Mock(validate=Mock()),
                oauth_scope_policy=self._cart_scope_policy(),
            )

    def test_customer_cart_factory_rejects_wrong_disclosure_purpose(self):
        with self.assertRaisesRegex(ValueError, "customer_cart_management"):
            composition.build_customer_cart_production_mcp_sdk_asgi_app(
                runtime_config=self._cart_config(purpose="customer_menu_browsing"),
                validators_by_issuer={
                    "https://auth.example.test": object(),
                    "https://guest-auth.example.test": object(),
                },
                guest_issuers=frozenset({"https://guest-auth.example.test"}),
                principal_resolver=Mock(spec=McpPrincipalContextResolver),
                schema_validator=Mock(validate=Mock()),
                oauth_scope_policy=self._cart_scope_policy(),
            )

    @override_settings(
        CAPABILITY_RATE_LIMIT_REDIS_URL="redis://different.example.test:6379/0",
        CAPABILITY_RATE_LIMIT_POLICIES={
            "guest_menu_search": {"capacity": 30, "refill_per_second": 1},
            "guest_cart_write": {"capacity": 8, "refill_per_second": 0.2},
        },
    )
    def test_customer_cart_factory_rejects_redis_url_mismatch(self):
        with self.assertRaisesRegex(ValueError, "exactly match"):
            composition.build_customer_cart_production_mcp_sdk_asgi_app(
                runtime_config=self._cart_config(),
                validators_by_issuer={
                    "https://auth.example.test": object(),
                    "https://guest-auth.example.test": object(),
                },
                guest_issuers=frozenset({"https://guest-auth.example.test"}),
                principal_resolver=Mock(spec=McpPrincipalContextResolver),
                schema_validator=Mock(validate=Mock()),
                oauth_scope_policy=self._cart_scope_policy(),
            )
