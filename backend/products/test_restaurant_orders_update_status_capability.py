from types import SimpleNamespace

from django.test import SimpleTestCase

from capabilities.types import (
    ActorContext, ActorType, Availability, ConfirmationMode, Effect,
    ExecutionContext, IdempotencyMode, Risk, TenantContext,
)
from products.capabilities.orders_update_status import (
    INPUT_SCHEMA,
    OUTPUT_SCHEMA,
    build_restaurant_member_order_status_update_capability,
    build_restaurant_member_order_status_update_registry,
)


def make_context(*, business_id="17", actor_id="7", permissions=None):
    return ExecutionContext(
        actor=ActorContext(
            actor_type=ActorType.RESTAURANT_MEMBER,
            actor_id=actor_id,
            permissions=frozenset(permissions or {"orders.update"}),
        ),
        tenant=TenantContext(business_id=business_id),
        channel="mcp",
        disclosure_purpose="restaurant_order_management",
        request_id="request-orders-update-status",
        correlation_id="correlation-orders-update-status",
        idempotency_key="idem-123",
    )


class RestaurantMemberOrdersUpdateStatusCapabilityTests(SimpleTestCase):
    def test_handler_delegates_only_status_and_trusted_context_ids(self):
        calls = []

        def update_status(**kwargs):
            calls.append(kwargs)
            return SimpleNamespace(order_id=91, status="preparing")

        capability = build_restaurant_member_order_status_update_capability(
            update_status=update_status,
        )
        result = capability.handler(
            {"order_id": 91, "status": "preparing"},
            make_context(),
        )

        self.assertEqual(result, {"id": 91, "status": "preparing"})
        self.assertEqual(calls, [{
            "business_id": 17,
            "order_id": 91,
            "actor_id": 7,
            "status": "preparing",
        }])

    def test_cancel_requires_both_cancel_and_inventory_permissions(self):
        capability = build_restaurant_member_order_status_update_capability(
            update_status=lambda **kwargs: SimpleNamespace(
                order_id=91, status="cancelled"
            )
        )
        from capabilities.types import CapabilityError

        with self.assertRaises(CapabilityError) as raised:
            capability.handler(
                {"order_id": 91, "status": "cancelled"},
                make_context(permissions={"orders.update", "orders.cancel"}),
            )
        self.assertEqual(raised.exception.code, "PERMISSION_DENIED")

    def test_inventory_sensitive_transitions_require_inventory_permission(self):
        capability = build_restaurant_member_order_status_update_capability(
            update_status=lambda **kwargs: SimpleNamespace(
                order_id=91, status="confirmed"
            )
        )
        from capabilities.types import CapabilityError

        with self.assertRaises(CapabilityError) as raised:
            capability.handler(
                {"order_id": 91, "status": "confirmed"},
                make_context(),
            )
        self.assertEqual(raised.exception.code, "PERMISSION_DENIED")

    def test_tenant_and_actor_must_be_server_resolved_positive_ids(self):
        capability = build_restaurant_member_order_status_update_capability(
            update_status=lambda **kwargs: self.fail("must not mutate")
        )
        from capabilities.types import CapabilityError

        for context in (
            make_context(business_id=None),
            make_context(business_id="0"),
            make_context(actor_id=None),
            make_context(actor_id="not-an-id"),
        ):
            with self.subTest(context=context):
                with self.assertRaises(CapabilityError) as raised:
                    capability.handler(
                        {"order_id": 91, "status": "preparing"}, context
                    )
                self.assertEqual(raised.exception.code, "TENANT_CONTEXT_INVALID")

    def test_contract_excludes_payment_and_tenant_authority_fields(self):
        self.assertFalse(INPUT_SCHEMA["additionalProperties"])
        self.assertEqual(INPUT_SCHEMA["required"], ["order_id", "status"])
        self.assertEqual(set(INPUT_SCHEMA["properties"]), {"order_id", "status"})
        self.assertNotIn("business_id", INPUT_SCHEMA["properties"])
        self.assertNotIn("actor_id", INPUT_SCHEMA["properties"])
        self.assertNotIn("payment_status", INPUT_SCHEMA["properties"])
        self.assertFalse(OUTPUT_SCHEMA["additionalProperties"])
        self.assertEqual(set(OUTPUT_SCHEMA["properties"]), {"id", "status"})

    def test_preflight_checks_transition_permissions_without_mutating_order(self):
        capability = build_restaurant_member_order_status_update_capability(
            update_status=lambda **kwargs: self.fail("preflight must not mutate"),
        )
        self.assertIsNotNone(capability.preflight_handler)
        from capabilities.types import CapabilityError

        with self.assertRaises(CapabilityError) as raised:
            capability.preflight_handler(
                {"order_id": 91, "status": "cancelled"},
                make_context(permissions={"orders.update", "orders.cancel"}),
            )
        self.assertEqual(raised.exception.code, "PERMISSION_DENIED")

        capability.preflight_handler(
            {"order_id": 91, "status": "cancelled"},
            make_context(permissions={
                "orders.update", "orders.cancel", "inventory.order.fulfill",
            }),
        )

    def test_definition_requires_confirmation_and_idempotency(self):
        capability = build_restaurant_member_order_status_update_capability()
        self.assertEqual(capability.effect, Effect.WRITE)
        self.assertEqual(capability.risk, Risk.HIGH)
        self.assertEqual(capability.confirmation, ConfirmationMode.EXPLICIT_USER)
        self.assertEqual(capability.idempotency, IdempotencyMode.REQUIRED)
        self.assertEqual(capability.availability, Availability.CONFIRMATION_ONLY)
        self.assertEqual(capability.required_scopes, frozenset({"orders.update"}))

    def test_registry_contains_only_update_status(self):
        registry = build_restaurant_member_order_status_update_registry(
            update_status=lambda **kwargs: SimpleNamespace(
                order_id=91, status="preparing"
            )
        )
        self.assertEqual(
            [(item.capability_id, item.version) for item in registry.definitions()],
            [("orders.update_status", "1.0.0")],
        )
