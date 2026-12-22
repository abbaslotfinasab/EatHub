from types import SimpleNamespace
from unittest import TestCase

from accounts.capabilities.business_currency_update import (
    DISCLOSURE_PURPOSE,
    INPUT_SCHEMA,
    RBAC_PERMISSION,
    VERSION,
    build_business_currency_update_capability_registry,
)
from capabilities.policy import CapabilityPolicy
from capabilities.schema_validation import JsonSchema202012Validator
from capabilities.types import (
    ActorContext,
    ActorType,
    Availability,
    CapabilityError,
    ConfirmationMode,
    Effect,
    ExecutionContext,
    IdempotencyMode,
    Risk,
    TenantContext,
    TenantMode,
)


def context(*, permissions=frozenset({RBAC_PERMISSION}), business_id="73"):
    return ExecutionContext(
        actor=ActorContext(
            actor_type=ActorType.RESTAURANT_MEMBER,
            actor_id="41",
            permissions=permissions,
        ),
        tenant=TenantContext(business_id=business_id),
        channel="mcp",
        disclosure_purpose=DISCLOSURE_PURPOSE,
        request_id="currency-request",
        correlation_id="currency-correlation",
        idempotency_key="currency-update-test-key",
    )


class BusinessCurrencyUpdateCapabilityTests(TestCase):
    def setUp(self):
        self.calls = []
        self.use_case = SimpleNamespace(execute=lambda **kwargs: self.calls.append(kwargs))
        self.definition = build_business_currency_update_capability_registry(
            use_case=self.use_case,
        ).resolve("businesses.update_currency", VERSION)
        self.validator = JsonSchema202012Validator()

    def test_is_owner_only_high_risk_confirmed_and_idempotent(self):
        self.assertEqual(self.definition.allowed_actor_types, frozenset({ActorType.RESTAURANT_MEMBER}))
        self.assertEqual(self.definition.tenant_mode, TenantMode.REQUIRED)
        self.assertEqual(self.definition.effect, Effect.WRITE)
        self.assertEqual(self.definition.risk, Risk.HIGH)
        self.assertEqual(self.definition.required_scopes, frozenset({RBAC_PERMISSION}))
        self.assertEqual(self.definition.confirmation, ConfirmationMode.EXPLICIT_USER)
        self.assertEqual(self.definition.idempotency, IdempotencyMode.REQUIRED)
        self.assertEqual(self.definition.availability, Availability.CONFIRMATION_ONLY)

    def test_handler_uses_only_trusted_tenant_and_canonical_use_case(self):
        result = self.definition.handler({"currency_code": "EUR"}, context())
        self.assertEqual(result, {"business_id": 73, "updated": True})
        self.assertEqual(self.calls, [{"business_id": 73, "currency_code": "EUR"}])

    def test_missing_permission_or_tenant_is_denied(self):
        with self.assertRaises(CapabilityError):
            CapabilityPolicy().authorize(
                self.definition,
                context(permissions=frozenset()),
                {"currency_code": "EUR"},
                require_confirmation=False,
            )
        with self.assertRaises(CapabilityError):
            CapabilityPolicy().authorize(
                self.definition,
                context(business_id=None),
                {"currency_code": "EUR"},
                require_confirmation=False,
            )

    def test_only_server_supported_currency_codes_are_accepted(self):
        self.validator.validate({"currency_code": "EUR"}, INPUT_SCHEMA)
        for payload in ({}, {"currency_code": "ZZZ"}, {"currency_code": "eur"}, {"business_id": 73, "currency_code": "EUR"}):
            with self.subTest(payload=payload), self.assertRaises(CapabilityError):
                self.validator.validate(payload, INPUT_SCHEMA)
