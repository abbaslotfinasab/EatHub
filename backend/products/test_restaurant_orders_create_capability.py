from uuid import uuid4

from django.test import SimpleTestCase

from capabilities.types import (
    ActorContext, ActorType, Availability, CapabilityError, ConfirmationMode,
    Effect, ExecutionContext, IdempotencyMode, Risk, TenantContext,
)
from products.capabilities.orders_create import (
    INPUT_SCHEMA,
    OUTPUT_SCHEMA,
    build_restaurant_member_order_create_capability,
    build_restaurant_member_order_create_registry,
)


def make_context(*, business_id="17", actor_id="7", permissions=None, key=None):
    return ExecutionContext(
        actor=ActorContext(
            actor_type=ActorType.RESTAURANT_MEMBER,
            actor_id=actor_id,
            permissions=frozenset(
                permissions if permissions is not None else {"orders.create"}
            ),
        ),
        tenant=TenantContext(business_id=business_id),
        channel="mcp",
        disclosure_purpose="restaurant_order_management",
        request_id="request-orders-create",
        correlation_id="correlation-orders-create",
        idempotency_key=key or str(uuid4()),
    )


class RestaurantMemberOrderCreateCapabilityTests(SimpleTestCase):
    def test_handler_delegates_order_data_and_trusted_tenant_actor(self):
        key = str(uuid4())
        calls = []

        def create_order(**kwargs):
            calls.append(kwargs)
            return 91

        capability = build_restaurant_member_order_create_capability(create_order=create_order)
        result = capability.handler({
            "idempotency_key": key,
            "order_type": "takeaway",
            "items": [{"menu_item_id": 12, "quantity": 2}],
        }, make_context(key=key))

        self.assertEqual(result, {"id": 91, "status": "pending"})
        self.assertEqual(calls[0]["business_id"], 17)
        self.assertEqual(calls[0]["actor_id"], 7)
        self.assertEqual(calls[0]["validated_data"]["idempotency_key"], key)
        self.assertEqual(calls[0]["validated_data"]["items"], [
            {"menu_item_id": 12, "quantity": 2, "notes": None},
        ])

    def test_preflight_binds_payload_idempotency_key_to_executor_key(self):
        key = str(uuid4())
        capability = build_restaurant_member_order_create_capability(
            create_order=lambda **_kwargs: self.fail("preflight must not create an order"),
        )
        payload = {
            "idempotency_key": str(uuid4()),
            "order_type": "dine_in",
            "items": [{"menu_item_id": 12, "quantity": 1}],
        }
        with self.assertRaises(CapabilityError) as raised:
            capability.preflight_handler(payload, make_context(key=key))
        self.assertEqual(raised.exception.code, "IDEMPOTENCY_KEY_MISMATCH")

    def test_missing_create_permission_is_denied_before_write(self):
        capability = build_restaurant_member_order_create_capability(
            create_order=lambda **_kwargs: self.fail("must not create"),
        )
        with self.assertRaises(CapabilityError) as raised:
            capability.handler({
                "idempotency_key": str(uuid4()),
                "order_type": "dine_in",
                "items": [{"menu_item_id": 12, "quantity": 1}],
            }, make_context(permissions=set()))
        self.assertEqual(raised.exception.code, "PERMISSION_DENIED")

    def test_invalid_tenant_or_actor_is_denied(self):
        capability = build_restaurant_member_order_create_capability(
            create_order=lambda **_kwargs: self.fail("must not create"),
        )
        for context in (
            make_context(business_id=None),
            make_context(business_id="0"),
            make_context(actor_id="not-an-id"),
        ):
            with self.subTest(context=context):
                with self.assertRaises(CapabilityError) as raised:
                    capability.handler({
                        "idempotency_key": str(uuid4()),
                        "order_type": "dine_in",
                        "items": [{"menu_item_id": 12, "quantity": 1}],
                    }, context)
                self.assertEqual(raised.exception.code, "TENANT_CONTEXT_INVALID")

    def test_contract_excludes_authority_and_payment_fields(self):
        self.assertFalse(INPUT_SCHEMA["additionalProperties"])
        self.assertNotIn("business_id", INPUT_SCHEMA["properties"])
        self.assertNotIn("actor_id", INPUT_SCHEMA["properties"])
        self.assertNotIn("status", INPUT_SCHEMA["properties"])
        self.assertNotIn("payment_status", INPUT_SCHEMA["properties"])
        self.assertFalse(OUTPUT_SCHEMA["additionalProperties"])

    def test_capability_is_high_risk_confirmed_and_idempotent(self):
        capability = build_restaurant_member_order_create_capability(
            create_order=lambda **_kwargs: 1,
        )
        self.assertEqual(capability.effect, Effect.WRITE)
        self.assertEqual(capability.risk, Risk.HIGH)
        self.assertEqual(capability.confirmation, ConfirmationMode.EXPLICIT_USER)
        self.assertEqual(capability.idempotency, IdempotencyMode.REQUIRED)
        self.assertEqual(capability.availability, Availability.CONFIRMATION_ONLY)
        self.assertEqual(capability.required_scopes, frozenset({"orders.create"}))

    def test_registry_publishes_only_order_creation(self):
        registry = build_restaurant_member_order_create_registry(
            create_order=lambda **_kwargs: 1,
        )
        self.assertEqual(
            [(item.capability_id, item.version) for item in registry.definitions()],
            [("orders.create_for_business", "1.0.0")],
        )
