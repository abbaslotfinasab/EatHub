from datetime import datetime, timezone
from types import SimpleNamespace

from django.test import SimpleTestCase

from capabilities.types import (
    ActorContext, ActorType, ExecutionContext, TenantContext,
)
from products.capabilities.orders_get import (
    INPUT_SCHEMA,
    OUTPUT_SCHEMA,
    build_restaurant_member_order_detail_capability,
    build_restaurant_member_order_detail_registry,
)


class FakeGetOrderDetail:
    def __init__(self, order):
        self.order = order
        self.calls = []

    def execute(self, *, business_id, order_id):
        self.calls.append((business_id, order_id))
        if self.order is not None and self.order.id == order_id:
            return self.order
        return None


def make_order(item_count=2):
    now = datetime(2026, 12, 15, tzinfo=timezone.utc)
    return SimpleNamespace(
        id=91,
        order_type="takeaway",
        currency="GBP",
        status="preparing",
        created_at=now,
        updated_at=now,
        # Deliberately include sensitive DTO fields to prove the MCP projection
        # does not serialize them.
        customer=SimpleNamespace(name="Private Customer", phone="555"),
        notes="private note",
        total_amount="999.00",
        payment_status="paid",
        items=tuple(
            SimpleNamespace(menu_item_name=f"Dish {i}", quantity=i + 1,
                            unit_price="100.00", notes="private item note")
            for i in range(item_count)
        ),
    )


def make_context(business_id="17", permissions=frozenset({"orders.view"})):
    return ExecutionContext(
        actor=ActorContext(
            actor_type=ActorType.RESTAURANT_MEMBER,
            actor_id="user-7",
            permissions=permissions,
        ),
        tenant=TenantContext(business_id=business_id),
        channel="mcp",
        disclosure_purpose="restaurant_order_management",
        request_id="request-orders-get",
        correlation_id="correlation-orders-get",
    )


class RestaurantMemberOrdersGetCapabilityTests(SimpleTestCase):
    def test_projects_only_minimized_order_detail(self):
        order = make_order()
        use_case = FakeGetOrderDetail(order)
        capability = build_restaurant_member_order_detail_capability(
            get_order_detail=use_case
        )

        result = capability.handler({"order_id": 91}, make_context())

        self.assertEqual(use_case.calls, [(17, 91)])
        self.assertEqual(result["id"], 91)
        self.assertEqual(result["status"], "preparing")
        self.assertEqual(result["currency"], "GBP")
        self.assertEqual(
            result["items"],
            [{"name": "Dish 0", "quantity": 1},
             {"name": "Dish 1", "quantity": 2}],
        )
        for forbidden in (
            "customer", "phone", "notes", "total_amount",
            "payment_status", "unit_price", "inventory_tracking_enabled",
        ):
            self.assertNotIn(forbidden, result)

    def test_item_projection_is_bounded_and_marks_truncation(self):
        capability = build_restaurant_member_order_detail_capability(
            get_order_detail=FakeGetOrderDetail(make_order(item_count=12))
        )
        result = capability.handler({"order_id": 91}, make_context())
        self.assertEqual(len(result["items"]), 10)
        self.assertTrue(result["items_truncated"])

    def test_missing_order_is_not_found(self):
        from capabilities.types import CapabilityError
        capability = build_restaurant_member_order_detail_capability(
            get_order_detail=FakeGetOrderDetail(None)
        )
        with self.assertRaises(CapabilityError) as raised:
            capability.handler({"order_id": 404}, make_context())
        self.assertEqual(raised.exception.code, "ORDER_NOT_FOUND")

    def test_tenant_is_resolved_only_from_trusted_context(self):
        capability = build_restaurant_member_order_detail_capability(
            get_order_detail=FakeGetOrderDetail(make_order())
        )
        from capabilities.types import CapabilityError
        with self.assertRaises(CapabilityError) as raised:
            capability.handler({"order_id": 91}, make_context(business_id=None))
        self.assertEqual(raised.exception.code, "TENANT_CONTEXT_INVALID")

    def test_registry_publishes_only_orders_get(self):
        registry = build_restaurant_member_order_detail_registry(
            get_order_detail=FakeGetOrderDetail(make_order())
        )
        definitions = registry.definitions()
        self.assertEqual(
            [(item.capability_id, item.version) for item in definitions],
            [("orders.get", "1.0.0")],
        )
        self.assertEqual(definitions[0].required_scopes, frozenset({"orders.view"}))
        self.assertEqual(definitions[0].allowed_actor_types,
                         frozenset({ActorType.RESTAURANT_MEMBER}))

    def test_contract_rejects_untrusted_selectors_and_sensitive_output(self):
        self.assertFalse(INPUT_SCHEMA["additionalProperties"])
        self.assertEqual(INPUT_SCHEMA["required"], ["order_id"])
        self.assertFalse(OUTPUT_SCHEMA["additionalProperties"])
        self.assertEqual(OUTPUT_SCHEMA["properties"]["items"]["maxItems"], 10)
        self.assertNotIn("business_id", INPUT_SCHEMA["properties"])
        self.assertNotIn("customer", OUTPUT_SCHEMA["properties"])
