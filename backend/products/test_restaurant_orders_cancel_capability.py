from types import SimpleNamespace

from django.test import SimpleTestCase

from capabilities.types import (
    ActorContext, ActorType, Availability, CapabilityError, ConfirmationMode,
    Effect, ExecutionContext, IdempotencyMode, Risk, TenantContext,
)
from products.capabilities.orders_cancel import (
    INPUT_SCHEMA,
    OUTPUT_SCHEMA,
    build_restaurant_member_order_cancel_capability,
    build_restaurant_member_order_cancel_registry,
)


PERMISSIONS = {"orders.cancel", "inventory.order.fulfill"}


def make_context(*, business_id="17", actor_id="7", permissions=None):
    return ExecutionContext(
        actor=ActorContext(
            actor_type=ActorType.RESTAURANT_MEMBER,
            actor_id=actor_id,
            permissions=frozenset(PERMISSIONS if permissions is None else permissions),
        ),
        tenant=TenantContext(business_id=business_id),
        channel="mcp",
        disclosure_purpose="restaurant_order_management",
        request_id="request-orders-cancel",
        correlation_id="correlation-orders-cancel",
        idempotency_key="idem-cancel-123",
    )


class RestaurantMemberOrdersCancelCapabilityTests(SimpleTestCase):
    def test_handler_uses_trusted_tenant_actor_and_fixed_cancel_status(self):
        calls = []
        capability = build_restaurant_member_order_cancel_capability(
            cancel_order=lambda **kwargs: (
                calls.append(kwargs) or SimpleNamespace(order_id=91, status="cancelled")
            ),
            get_order=lambda **kwargs: SimpleNamespace(
                id=91, status="confirmed", payment_status="unpaid"
            ),
        )
        result = capability.handler({"order_id": 91}, make_context())
        self.assertEqual(result, {"id": 91, "status": "cancelled"})
        self.assertEqual(calls, [{
            "business_id": 17, "order_id": 91, "actor_id": 7, "status": "cancelled",
        }])

    def test_paid_order_is_rejected_before_confirmation_or_mutation(self):
        capability = build_restaurant_member_order_cancel_capability(
            cancel_order=lambda **kwargs: self.fail("paid order must not mutate"),
            get_order=lambda **kwargs: SimpleNamespace(
                id=91, status="confirmed", payment_status="paid"
            ),
        )
        with self.assertRaises(CapabilityError) as raised:
            capability.preflight_handler({"order_id": 91}, make_context())
        self.assertEqual(raised.exception.code, "ORDER_PAID_REFUND_REQUIRED")

    def test_requires_cancel_and_inventory_permissions(self):
        capability = build_restaurant_member_order_cancel_capability(
            cancel_order=lambda **kwargs: self.fail("permission check must run first"),
            get_order=lambda **kwargs: self.fail("permission check must run first"),
        )
        with self.assertRaises(CapabilityError) as raised:
            capability.preflight_handler(
                {"order_id": 91},
                make_context(permissions={"orders.cancel"}),
            )
        self.assertEqual(raised.exception.code, "PERMISSION_DENIED")

    def test_tenant_and_actor_are_server_resolved_positive_ids(self):
        capability = build_restaurant_member_order_cancel_capability(
            cancel_order=lambda **kwargs: self.fail("invalid context must not mutate"),
            get_order=lambda **kwargs: self.fail("invalid context must not read"),
        )
        for context in (
            make_context(business_id=None),
            make_context(business_id="0"),
            make_context(actor_id=None),
            make_context(actor_id="invalid"),
        ):
            with self.subTest(context=context):
                with self.assertRaises(CapabilityError) as raised:
                    capability.preflight_handler({"order_id": 91}, context)
                self.assertEqual(raised.exception.code, "TENANT_CONTEXT_INVALID")

    def test_missing_or_terminal_order_is_rejected(self):
        for order, expected in (
            (None, "ORDER_NOT_FOUND"),
            (SimpleNamespace(status="cancelled", payment_status="unpaid"), "ORDER_NOT_CANCELLABLE"),
            (SimpleNamespace(status="completed", payment_status="unpaid"), "ORDER_NOT_CANCELLABLE"),
            (SimpleNamespace(status="failed", payment_status="unpaid"), "ORDER_NOT_CANCELLABLE"),
        ):
            capability = build_restaurant_member_order_cancel_capability(
                get_order=lambda **kwargs: order,
                cancel_order=lambda **kwargs: self.fail("invalid order must not mutate"),
            )
            with self.subTest(expected=expected, order=order):
                with self.assertRaises(CapabilityError) as raised:
                    capability.preflight_handler({"order_id": 91}, make_context())
                self.assertEqual(raised.exception.code, expected)

    def test_contract_and_confirmation_safety(self):
        capability = build_restaurant_member_order_cancel_capability(
            cancel_order=lambda **kwargs: SimpleNamespace(order_id=91, status="cancelled"),
            get_order=lambda **kwargs: SimpleNamespace(
                id=91, status="confirmed", payment_status="unpaid"
            ),
        )
        self.assertEqual(INPUT_SCHEMA["required"], ["order_id"])
        self.assertFalse(INPUT_SCHEMA["additionalProperties"])
        self.assertNotIn("business_id", INPUT_SCHEMA["properties"])
        self.assertNotIn("actor_id", INPUT_SCHEMA["properties"])
        self.assertEqual(OUTPUT_SCHEMA["properties"]["status"]["const"], "cancelled")
        self.assertEqual(capability.effect, Effect.WRITE)
        self.assertEqual(capability.risk, Risk.HIGH)
        self.assertEqual(capability.confirmation, ConfirmationMode.EXPLICIT_USER)
        self.assertEqual(capability.idempotency, IdempotencyMode.REQUIRED)
        self.assertEqual(capability.availability, Availability.CONFIRMATION_ONLY)
        self.assertEqual(capability.required_scopes, frozenset({"orders.cancel"}))

    def test_registry_publishes_only_dedicated_cancel(self):
        registry = build_restaurant_member_order_cancel_registry(
            cancel_order=lambda **kwargs: SimpleNamespace(order_id=91, status="cancelled"),
            get_order=lambda **kwargs: SimpleNamespace(
                id=91, status="confirmed", payment_status="unpaid"
            ),
        )
        self.assertEqual(
            [(item.capability_id, item.version) for item in registry.definitions()],
            [("orders.cancel", "1.0.0")],
        )
