from unittest import TestCase

from accounts.capabilities.business_menu_mutations import (
    DISCLOSURE_PURPOSE,
    RATE_LIMIT_CLASS,
    VERSION,
    build_business_menu_mutation_capability_registry,
)
from capabilities.schema_validation import JsonSchema202012Validator
from capabilities.types import (
    ActorContext, ActorType, Availability, CapabilityError, ConfirmationMode,
    Effect, ExecutionContext, IdempotencyMode, Risk, TenantContext, TenantMode,
)

_PERMISSIONS = frozenset({"products.create", "products.update", "products.delete"})


def _context(*, permissions=_PERMISSIONS, business_id="73", idempotency_key="menu-write-test"):
    return ExecutionContext(
        actor=ActorContext(
            actor_type=ActorType.RESTAURANT_MEMBER,
            actor_id="41",
            permissions=permissions,
        ),
        tenant=TenantContext(business_id=business_id),
        channel="mcp",
        disclosure_purpose=DISCLOSURE_PURPOSE,
        request_id="request-1",
        correlation_id="correlation-1",
        idempotency_key=idempotency_key,
    )


class BusinessMenuMutationCapabilityTests(TestCase):
    def setUp(self):
        self.registry = build_business_menu_mutation_capability_registry()
        self.validator = JsonSchema202012Validator()

    def test_registry_contains_only_six_high_risk_confirmation_gated_writes(self):
        definitions = self.registry.definitions()
        self.assertEqual(
            {item.capability_id for item in definitions},
            {
                "menus.create", "menus.update", "menus.delete",
                "menus.create_item", "menus.update_item", "menus.delete_item",
            },
        )
        for definition in definitions:
            with self.subTest(capability=definition.capability_id):
                self.assertEqual(definition.version, VERSION)
                self.assertEqual(definition.allowed_actor_types, frozenset({ActorType.RESTAURANT_MEMBER}))
                self.assertEqual(definition.tenant_mode, TenantMode.REQUIRED)
                self.assertEqual(definition.effect, Effect.WRITE)
                self.assertEqual(definition.risk, Risk.HIGH)
                self.assertEqual(definition.confirmation, ConfirmationMode.EXPLICIT_USER)
                self.assertEqual(definition.idempotency, IdempotencyMode.REQUIRED)
                self.assertEqual(definition.availability, Availability.CONFIRMATION_ONLY)
                self.assertEqual(definition.rate_limit_class, RATE_LIMIT_CLASS)

    def test_preflight_requires_trusted_tenant_live_permission_and_idempotency(self):
        definition = self.registry.resolve("menus.delete", VERSION)
        definition.preflight_handler({"menu_id": 17}, _context())
        cases = (
            (_context(permissions=frozenset()), "PERMISSION_DENIED"),
            (_context(business_id=None), "TENANT_CONTEXT_INVALID"),
            (_context(idempotency_key=None), "IDEMPOTENCY_KEY_REQUIRED"),
        )
        for context, expected_code in cases:
            with self.subTest(code=expected_code), self.assertRaises(CapabilityError) as raised:
                definition.preflight_handler({"menu_id": 17}, context)
            self.assertEqual(raised.exception.code, expected_code)

    def test_input_contracts_reject_tenant_authority_and_bound_nested_items(self):
        cases = {
            "menus.create": {"name": "Lunch", "category": "Food", "items": [{"name": "Soup", "price": 12.5}]},
            "menus.update": {"menu_id": 17, "name": "Dinner"},
            "menus.delete": {"menu_id": 17},
            "menus.create_item": {"menu_id": 17, "name": "Soup", "price": 12.5},
            "menus.update_item": {"item_id": 23, "is_available": False},
            "menus.delete_item": {"item_id": 23},
        }
        for capability_id, payload in cases.items():
            definition = self.registry.resolve(capability_id, VERSION)
            with self.subTest(capability=capability_id):
                self.validator.validate(payload, definition.input_schema)
                with self.assertRaises(CapabilityError):
                    self.validator.validate({**payload, "business_id": 999}, definition.input_schema)

    def test_delete_input_requires_positive_ids_and_rejects_extra_fields(self):
        definition = self.registry.resolve("menus.delete", VERSION)
        for payload in ({"menu_id": 0}, {"menu_id": -1}, {"menu_id": 2, "force": True}):
            with self.subTest(payload=payload), self.assertRaises(CapabilityError):
                self.validator.validate(payload, definition.input_schema)
