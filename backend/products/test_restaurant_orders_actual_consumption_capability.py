from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from django.test import SimpleTestCase

from capabilities.types import (
    ActorContext, ActorType, Availability, CapabilityError, ConfirmationMode,
    Effect, ExecutionContext, IdempotencyMode, Risk, TenantContext,
)
from products.application.order_actual_consumption import (
    OrderActualConsumptionInput, OrderActualConsumptionLineInput,
    OrderActualConsumptionResult,
)
from products.capabilities.orders_actual_consumption import (
    INPUT_SCHEMA, OUTPUT_SCHEMA,
    build_restaurant_member_actual_consumption_capability,
    build_restaurant_member_actual_consumption_registry,
)


def make_context(*, business_id="17", actor_id="7", permissions=None, key=None):
    return ExecutionContext(
        actor=ActorContext(
            actor_type=ActorType.RESTAURANT_MEMBER,
            actor_id=actor_id,
            permissions=frozenset(permissions if permissions is not None else {
                "orders.update", "inventory.order.fulfill",
            }),
        ),
        tenant=TenantContext(business_id=business_id),
        channel="mcp",
        disclosure_purpose="restaurant_order_management",
        request_id="request-consumption",
        correlation_id="correlation-consumption",
        idempotency_key=key or str(uuid4()),
    )


class RestaurantActualConsumptionCapabilityTests(SimpleTestCase):
    def setUp(self):
        self.key = uuid4()
        self.payload = {
            "order_id": 91,
            "idempotency_key": str(self.key),
            "lines": [{"requirement_id": 11, "quantity": "1.250", "unit": "kg"}],
        }

    @patch("products.capabilities.orders_actual_consumption.Order.objects.filter")
    @patch("products.capabilities.orders_actual_consumption.OrderItemIngredientRequirement.objects.filter")
    def test_handler_delegates_only_trusted_context_and_validated_lines(self, requirements, orders):
        orders.return_value.first.return_value = SimpleNamespace(pk=91)
        requirements.return_value.count.return_value = 1
        expected = SimpleNamespace(
            id=3, order_id=91, inventory_operation_id=8,
            lines=(SimpleNamespace(requirement_id=11),),
        )
        calls = []
        capability = build_restaurant_member_actual_consumption_capability(
            record_consumption=lambda **kwargs: calls.append(kwargs) or expected,
        )
        result = capability.handler(self.payload, make_context(key=str(self.key)))
        self.assertEqual(result, {
            "id": 3, "order_id": 91, "line_count": 1, "inventory_operation_id": 8,
        })
        data = calls[0]["data"]
        self.assertEqual(data.business_id, 17)
        self.assertEqual(data.actor_id, 7)
        self.assertEqual(data.idempotency_key, self.key)
        self.assertEqual(data.lines, (OrderActualConsumptionLineInput(11, "1.250", "kg"),))

    @patch("products.capabilities.orders_actual_consumption.Order.objects.filter")
    @patch("products.capabilities.orders_actual_consumption.OrderItemIngredientRequirement.objects.filter")
    def test_preflight_is_read_only_and_tenant_scoped(self, requirements, orders):
        orders.return_value.first.return_value = SimpleNamespace(pk=91)
        requirements.return_value.count.return_value = 1
        capability = build_restaurant_member_actual_consumption_capability(
            record_consumption=lambda **_kwargs: self.fail("preflight must not mutate"),
        )
        capability.preflight_handler(self.payload, make_context(key=str(self.key)))
        orders.assert_called_once_with(pk=91, business_id=17, status="preparing")
        requirements.assert_called_once()
        self.assertEqual(requirements.call_args.kwargs["snapshot__business_id"], 17)
        self.assertEqual(requirements.call_args.kwargs["snapshot__order_id"], 91)

    def test_missing_permissions_and_idempotency_mismatch_are_denied(self):
        capability = build_restaurant_member_actual_consumption_capability(
            record_consumption=lambda **_kwargs: self.fail("must not mutate"),
        )
        for context, payload, expected in (
            (make_context(permissions={"orders.update"}), self.payload, "PERMISSION_DENIED"),
            (make_context(key=str(uuid4())), self.payload, "IDEMPOTENCY_KEY_MISMATCH"),
            (make_context(business_id="0"), self.payload, "TENANT_CONTEXT_INVALID"),
        ):
            with self.assertRaises(CapabilityError) as raised:
                capability.preflight_handler(payload, context)
            self.assertEqual(raised.exception.code, expected)

    def test_duplicate_and_cross_order_requirements_are_rejected(self):
        capability = build_restaurant_member_actual_consumption_capability()
        duplicate = {**self.payload, "lines": self.payload["lines"] * 2}
        with patch("products.capabilities.orders_actual_consumption.Order.objects.filter") as orders, patch(
            "products.capabilities.orders_actual_consumption.OrderItemIngredientRequirement.objects.filter"
        ) as requirements:
            orders.return_value.first.return_value = SimpleNamespace(pk=91)
            requirements.return_value.count.return_value = 1
            with self.assertRaises(CapabilityError):
                capability.preflight_handler(duplicate, make_context(key=str(self.key)))
        with patch("products.capabilities.orders_actual_consumption.Order.objects.filter") as orders, patch(
            "products.capabilities.orders_actual_consumption.OrderItemIngredientRequirement.objects.filter"
        ) as requirements:
            orders.return_value.first.return_value = SimpleNamespace(pk=91)
            requirements.return_value.count.return_value = 0
            with self.assertRaises(CapabilityError):
                capability.preflight_handler(self.payload, make_context(key=str(self.key)))

    def test_contract_and_confirmation_invariants(self):
        self.assertFalse(INPUT_SCHEMA["additionalProperties"])
        self.assertEqual(set(INPUT_SCHEMA["properties"]), {"order_id", "idempotency_key", "lines"})
        self.assertFalse(OUTPUT_SCHEMA["additionalProperties"])
        capability = build_restaurant_member_actual_consumption_capability(
            record_consumption=lambda **_kwargs: None,
        )
        self.assertEqual(capability.effect, Effect.WRITE)
        self.assertEqual(capability.risk, Risk.HIGH)
        self.assertEqual(capability.confirmation, ConfirmationMode.EXPLICIT_USER)
        self.assertEqual(capability.idempotency, IdempotencyMode.REQUIRED)
        self.assertEqual(capability.availability, Availability.CONFIRMATION_ONLY)
        self.assertEqual(capability.required_scopes, frozenset({"orders.update"}))

    def test_registry_publishes_only_actual_consumption(self):
        registry = build_restaurant_member_actual_consumption_registry(
            record_consumption=lambda **_kwargs: None,
        )
        self.assertEqual(
            [(item.capability_id, item.version) for item in registry.definitions()],
            [("orders.record_actual_consumption", "1.0.0")],
        )
