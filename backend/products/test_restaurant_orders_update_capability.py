from types import SimpleNamespace
from unittest.mock import patch

from django.test import SimpleTestCase

from capabilities.types import (
    ActorContext, ActorType, Availability, CapabilityError, ConfirmationMode,
    Effect, ExecutionContext, IdempotencyMode, Risk, TenantContext,
)
from products.capabilities.orders_update import (
    INPUT_SCHEMA,
    OUTPUT_SCHEMA,
    build_restaurant_member_order_update_capability,
    build_restaurant_member_order_update_registry,
)


def make_context(*, business_id="17", actor_id="7", permissions=None):
    return ExecutionContext(
        actor=ActorContext(
            actor_type=ActorType.RESTAURANT_MEMBER,
            actor_id=actor_id,
            permissions=frozenset(
                permissions if permissions is not None else {"orders.update"}
            ),
        ),
        tenant=TenantContext(business_id=business_id),
        channel="mcp",
        disclosure_purpose="restaurant_order_management",
        request_id="request-orders-update",
        correlation_id="correlation-orders-update",
        idempotency_key="idem-orders-update",
    )


class RestaurantMemberOrderUpdateCapabilityTests(SimpleTestCase):
    @patch("products.capabilities.orders_update.Order.objects.filter")
    def test_handler_delegates_only_allowlisted_fields_and_trusted_context(self, order_filter):
        order_filter.return_value.exists.return_value = True
        calls = []

        def update_order(**kwargs):
            calls.append(kwargs)
            return 91

        capability = build_restaurant_member_order_update_capability(
            update_order=update_order,
        )
        payload = {
            "order_id": 91,
            "table": 4,
            "order_type": "dine_in",
            "notes": "Window seat",
        }
        result = capability.handler(payload, make_context())

        self.assertEqual(result, {"id": 91, "updated": True})
        self.assertEqual(calls, [{
            "business_id": 17,
            "order_id": 91,
            "actor_id": 7,
            "validated_data": {
                "table": 4,
                "order_type": "dine_in",
                "notes": "Window seat",
            },
        }])

    @patch("products.capabilities.orders_update.Order.objects.filter")
    def test_preflight_is_tenant_scoped_and_never_mutates(self, order_filter):
        order_filter.return_value.exists.return_value = True
        capability = build_restaurant_member_order_update_capability(
            update_order=lambda **_kwargs: self.fail("preflight must not mutate"),
        )

        capability.preflight_handler(
            {"order_id": 91, "notes": "Updated"},
            make_context(),
        )

        order_filter.assert_called_once_with(pk=91, business_id=17)

    def test_permission_and_trusted_context_are_required(self):
        capability = build_restaurant_member_order_update_capability(
            update_order=lambda **_kwargs: self.fail("must not mutate"),
        )
        for context, expected in (
            (make_context(permissions=set()), "PERMISSION_DENIED"),
            (make_context(business_id="0"), "TENANT_CONTEXT_INVALID"),
            (make_context(actor_id="not-an-id"), "TENANT_CONTEXT_INVALID"),
        ):
            with self.subTest(expected=expected), self.assertRaises(CapabilityError) as raised:
                capability.preflight_handler(
                    {"order_id": 91, "notes": "Updated"},
                    context,
                )
            self.assertEqual(raised.exception.code, expected)

    @patch("products.capabilities.orders_update.Order.objects.filter")
    def test_cross_tenant_or_missing_order_fails_closed(self, order_filter):
        order_filter.return_value.exists.return_value = False
        capability = build_restaurant_member_order_update_capability(
            update_order=lambda **_kwargs: self.fail("must not mutate"),
        )
        with self.assertRaises(CapabilityError) as raised:
            capability.preflight_handler(
                {"order_id": 91, "notes": "Updated"},
                make_context(),
            )
        self.assertEqual(raised.exception.code, "ORDER_NOT_FOUND")
        order_filter.assert_called_once_with(pk=91, business_id=17)

    def test_empty_or_unsupported_changes_are_rejected(self):
        capability = build_restaurant_member_order_update_capability()
        for payload in (
            {"order_id": 91},
            {"order_id": 91, "payment_status": "paid"},
            {"order_id": 91, "status": "completed"},
            {"order_id": 91, "customer_id": 4},
        ):
            with self.subTest(payload=payload), self.assertRaises(CapabilityError):
                capability.preflight_handler(payload, make_context())

    def test_contract_excludes_financial_lifecycle_and_authority_fields(self):
        self.assertFalse(INPUT_SCHEMA["additionalProperties"])
        self.assertEqual(INPUT_SCHEMA["required"], ["order_id"])
        self.assertEqual(set(INPUT_SCHEMA["properties"]), {
            "order_id", "table", "order_type", "notes",
        })
        for field in (
            "business_id", "actor_id", "customer_id", "items", "discount",
            "tax", "payment_status", "payment_method", "status", "idempotency_key",
        ):
            self.assertNotIn(field, INPUT_SCHEMA["properties"])
        self.assertFalse(OUTPUT_SCHEMA["additionalProperties"])
        self.assertEqual(set(OUTPUT_SCHEMA["properties"]), {"id", "updated"})

    def test_capability_requires_confirmation_and_idempotency(self):
        capability = build_restaurant_member_order_update_capability()
        self.assertEqual(capability.effect, Effect.WRITE)
        self.assertEqual(capability.risk, Risk.HIGH)
        self.assertEqual(capability.confirmation, ConfirmationMode.EXPLICIT_USER)
        self.assertEqual(capability.idempotency, IdempotencyMode.REQUIRED)
        self.assertEqual(capability.availability, Availability.CONFIRMATION_ONLY)
        self.assertEqual(capability.required_scopes, frozenset({"orders.update"}))

    def test_registry_publishes_only_order_update(self):
        registry = build_restaurant_member_order_update_registry(
            update_order=lambda **_kwargs: 91,
        )
        self.assertEqual(
            [(item.capability_id, item.version) for item in registry.definitions()],
            [("orders.update", "1.0.0")],
        )
