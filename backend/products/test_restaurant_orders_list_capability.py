from datetime import datetime, timezone
from types import SimpleNamespace

from django.test import TestCase, SimpleTestCase

from accounts.models import Business
from capabilities.dispatcher import CapabilityDispatcher
from capabilities.policy import CapabilityPolicy
from capabilities.schema_validation import JsonSchema202012Validator
from capabilities.types import (
    ActorContext,
    ActorType,
    CapabilityError,
    ExecutionContext,
    TenantContext,
)
from mcp_sdk_spike.django_adapter_composition import (
    build_restaurant_member_orders_mcp_capability_adapter,
)
from mcp_sdk_spike.token_validation_contract import (
    OAuthScopeDeniedError,
    OAuthScopePolicy,
    OAuthScopeRequirement,
)
from products.capabilities.orders_list import (
    INPUT_SCHEMA,
    build_restaurant_member_orders_capability_registry,
    build_restaurant_orders_list_capability,
)
from products.models import Order, OrderItem


class _RateLimiter:
    def check(self, **_kwargs):
        return None


class _AuditSink:
    def __init__(self):
        self.events = []

    def record(self, event):
        self.events.append(event)


class _UnusedTokenValidator:
    def validate_access_token(self, **_kwargs):
        raise AssertionError("Listing tools must not authenticate a call.")


class _UnusedPrincipalResolver:
    def resolve(self, **_kwargs):
        raise AssertionError("Listing tools must not resolve a principal.")


def _context(*, permissions=frozenset({"orders.view"}), business_id="1"):
    return ExecutionContext(
        actor=ActorContext(
            actor_type=ActorType.RESTAURANT_MEMBER,
            actor_id="user-41",
            permissions=permissions,
        ),
        tenant=TenantContext(business_id=business_id),
        channel="mcp",
        disclosure_purpose="restaurant_service",
        request_id="orders-list-request",
        correlation_id="orders-list-correlation",
    )


class RestaurantOrdersListCapabilityUnitTests(SimpleTestCase):
    def setUp(self):
        self.created = datetime(2026, 12, 15, 8, 30, tzinfo=timezone.utc)
        self.updated = datetime(2026, 12, 15, 8, 35, tzinfo=timezone.utc)
        self.order = SimpleNamespace(
            id=77,
            order_type="dine_in",
            currency="GBP",
            status="preparing",
            created_at=self.created,
            updated_at=self.updated,
            items=(
                SimpleNamespace(
                    menu_item_name="Margherita",
                    quantity=2,
                    notes="sensitive item note",
                    unit_price="15.00",
                ),
            ),
            customer=SimpleNamespace(name="Private Customer", phone="+491234"),
            total_amount="30.00",
            payment_method="cash",
            payment_status="paid",
            notes="private order note",
            customer_balance="0.00",
        )

    def test_handler_uses_only_server_tenant_and_fixed_bounded_read(self):
        calls = []

        def reader(**kwargs):
            calls.append(kwargs)
            return SimpleNamespace(count=1, results=(self.order,))

        capability = build_restaurant_orders_list_capability(reader=reader)
        result = capability.handler({"limit": 10, "offset": 0}, _context(business_id="17"))

        self.assertEqual(calls, [{
            "business_id": 17,
            "filters": {},
            "ordering": "-created_at",
            "offset": 0,
            "limit": 10,
        }])
        self.assertEqual(result["count"], 1)
        self.assertEqual(result["results"][0], {
            "id": 77,
            "order_type": "dine_in",
            "currency": "GBP",
            "status": "preparing",
            "created_at": self.created.isoformat(),
            "updated_at": self.updated.isoformat(),
            "item_count": 1,
            "items_truncated": False,
            "items": [{"name": "Margherita", "quantity": 2}],
        })
        self.assertNotIn("customer", result["results"][0])
        self.assertNotIn("total_amount", result["results"][0])
        self.assertNotIn("payment_status", result["results"][0])
        self.assertNotIn("notes", result["results"][0])
        self.assertNotIn("unit_price", result["results"][0]["items"][0])

    def test_item_projection_is_bounded_and_reports_truncation(self):
        many_items = tuple(
            SimpleNamespace(menu_item_name=f"Dish {index}", quantity=1)
            for index in range(12)
        )
        order = SimpleNamespace(
            id=78,
            order_type="takeaway",
            currency=None,
            status="pending",
            created_at=self.created,
            updated_at=self.updated,
            items=many_items,
        )
        capability = build_restaurant_orders_list_capability(
            reader=lambda **_kwargs: SimpleNamespace(count=1, results=(order,)),
        )
        result = capability.handler({"limit": 20, "offset": 0}, _context())
        row = result["results"][0]
        self.assertEqual(row["item_count"], 12)
        self.assertEqual(len(row["items"]), 10)
        self.assertTrue(row["items_truncated"])

    def test_registry_is_explicit_and_restaurant_member_only(self):
        registry = build_restaurant_member_orders_capability_registry(
            reader=lambda **_kwargs: SimpleNamespace(count=0, results=()),
        )
        definitions = registry.definitions()
        self.assertEqual(
            [(item.capability_id, item.version) for item in definitions],
            [("orders.list", "1.0.0")],
        )
        definition = definitions[0]
        self.assertEqual(definition.allowed_actor_types, frozenset({ActorType.RESTAURANT_MEMBER}))
        self.assertEqual(definition.required_scopes, frozenset({"orders.view"}))
        self.assertEqual(definition.data_classification, "business_confidential")

    def test_dispatcher_requires_server_resolved_tenant_and_orders_view_permission(self):
        registry = build_restaurant_member_orders_capability_registry(
            reader=lambda **_kwargs: SimpleNamespace(count=0, results=()),
        )
        audit = _AuditSink()
        dispatcher = CapabilityDispatcher(
            registry=registry,
            validator=JsonSchema202012Validator(),
            policy=CapabilityPolicy(),
            audit_sink=audit,
            rate_limiter=_RateLimiter(),
        )

        with self.assertRaises(CapabilityError) as denied:
            dispatcher.invoke(
                capability_id="orders.list",
                version="1.0.0",
                input_data={"limit": 10, "offset": 0},
                context=_context(permissions=frozenset()),
            )
        self.assertEqual(denied.exception.code, "PERMISSION_DENIED")

        with self.assertRaises(CapabilityError) as missing_tenant:
            dispatcher.invoke(
                capability_id="orders.list",
                version="1.0.0",
                input_data={"limit": 10, "offset": 0},
                context=_context(business_id=None),
            )
        self.assertEqual(missing_tenant.exception.code, "TENANT_CONTEXT_INVALID")

    def test_input_contract_rejects_tenant_and_search_authority_fields(self):
        validator = JsonSchema202012Validator()
        for payload in (
            {"limit": 10, "offset": 0, "business_id": "999"},
            {"limit": 10, "offset": 0, "search": "customer phone"},
            {"limit": 0, "offset": 0},
            {"limit": 10, "offset": 10001},
            {"limit": 21, "offset": 0},
        ):
            with self.subTest(payload=payload):
                with self.assertRaises(Exception):
                    validator.validate(payload, INPUT_SCHEMA)

    def test_oauth_scope_is_a_separate_gate_from_eathub_rbac(self):
        policy = OAuthScopePolicy((
            OAuthScopeRequirement(
                capability_id="orders.list",
                required_scopes=frozenset({"eathub:orders:read"}),
            ),
        ))
        with self.assertRaises(OAuthScopeDeniedError):
            policy.authorize(capability_id="orders.list", granted_scopes=frozenset({"orders.view"}))
        policy.authorize(
            capability_id="orders.list",
            granted_scopes=frozenset({"eathub:orders:read"}),
        )

    def test_mcp_composition_publishes_only_orders_list_with_fixed_oauth_scope(self):
        adapter = build_restaurant_member_orders_mcp_capability_adapter(
            token_validator=_UnusedTokenValidator(),
            principal_resolver=_UnusedPrincipalResolver(),
            expected_issuer="https://identity.example.test",
            expected_audience="https://api.eathub.example",
            allowed_client_ids=frozenset({"eathub-mcp"}),
            rate_limiter=_RateLimiter(),
        )
        self.assertEqual(set(adapter._published), {"orders.list"})
        with self.assertRaises(OAuthScopeDeniedError):
            adapter._oauth_scope_policy.authorize(
                capability_id="orders.list",
                granted_scopes=frozenset({"orders.view"}),
            )
        adapter._oauth_scope_policy.authorize(
            capability_id="orders.list",
            granted_scopes=frozenset({"eathub:orders:read"}),
        )


class RestaurantOrdersListTenantIsolationTests(TestCase):
    def test_repository_returns_only_orders_from_server_resolved_business(self):
        business = Business.objects.create(name="Orders List Restaurant")
        other_business = Business.objects.create(name="Other Orders Restaurant")
        order = Order.objects.create(
            business=business,
            order_type=Order.OrderType.DINE_IN,
            status=Order.Status.PREPARING,
        )
        foreign_order = Order.objects.create(
            business=other_business,
            order_type=Order.OrderType.TAKEAWAY,
            status=Order.Status.PENDING,
        )
        OrderItem.objects.create(
            order=order,
            menu_item_name="Margherita",
            quantity=2,
            unit_price="12.00",
            total_price="24.00",
        )
        OrderItem.objects.create(
            order=foreign_order,
            menu_item_name="Foreign Dish",
            quantity=1,
            unit_price="9.00",
            total_price="9.00",
        )

        from products.bootstrap import list_orders_read
        capability = build_restaurant_orders_list_capability(reader=list_orders_read)
        result = capability.handler(
            {"limit": 20, "offset": 0},
            _context(business_id=str(business.pk)),
        )

        self.assertEqual(result["count"], 1)
        self.assertEqual([row["id"] for row in result["results"]], [order.pk])
        self.assertEqual(result["results"][0]["items"], [{"name": "Margherita", "quantity": 2}])
        self.assertNotIn(foreign_order.pk, [row["id"] for row in result["results"]])
