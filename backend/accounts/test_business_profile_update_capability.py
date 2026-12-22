from types import SimpleNamespace
from unittest import TestCase

from accounts.capabilities.business_profile_update import (
    DISCLOSURE_PURPOSE,
    INPUT_SCHEMA,
    OUTPUT_SCHEMA,
    RATE_LIMIT_CLASS,
    RBAC_PERMISSION,
    VERSION,
    build_business_profile_update_capability_registry,
)
from accounts.application.update_business_profile import BusinessProfileNotFoundError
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
        request_id="request-1",
        correlation_id="correlation-1",
        idempotency_key="profile-update-test-key",
    )


class BusinessProfileUpdateCapabilityTests(TestCase):
    def setUp(self):
        self.calls = []
        self.use_case = SimpleNamespace(execute=lambda **kwargs: self.calls.append(kwargs))
        self.registry = build_business_profile_update_capability_registry(use_case=self.use_case)
        self.definition = self.registry.resolve("businesses.update_profile", VERSION)
        self.validator = JsonSchema202012Validator()

    def test_is_high_risk_confirmation_only_owner_write(self):
        definition = self.definition
        self.assertEqual(definition.allowed_actor_types, frozenset({ActorType.RESTAURANT_MEMBER}))
        self.assertEqual(definition.tenant_mode, TenantMode.REQUIRED)
        self.assertEqual(definition.effect, Effect.WRITE)
        self.assertEqual(definition.risk, Risk.HIGH)
        self.assertEqual(definition.required_scopes, frozenset({RBAC_PERMISSION}))
        self.assertEqual(definition.confirmation, ConfirmationMode.EXPLICIT_USER)
        self.assertEqual(definition.idempotency, IdempotencyMode.REQUIRED)
        self.assertEqual(definition.availability, Availability.CONFIRMATION_ONLY)
        self.assertEqual(definition.rate_limit_class, RATE_LIMIT_CLASS)

    def test_policy_requires_live_owner_permission_and_tenant(self):
        CapabilityPolicy().authorize(self.definition, context(), {"name": "New name"}, require_confirmation=False)
        with self.assertRaises(CapabilityError) as denied:
            CapabilityPolicy().authorize(
                self.definition,
                context(permissions=frozenset()),
                {"name": "New name"},
                require_confirmation=False,
            )
        self.assertEqual(denied.exception.code, "PERMISSION_DENIED")
        with self.assertRaises(CapabilityError):
            CapabilityPolicy().authorize(
                self.definition,
                context(business_id=None),
                {"name": "New name"},
                require_confirmation=False,
            )

    def test_handler_uses_only_trusted_tenant_and_canonical_use_case(self):
        result = self.definition.handler(
            {"name": "New name", "number": "", "address": "Main Street", "currency_code": "EUR"},
            context(),
        )
        self.assertEqual(result, {"business_id": 73, "updated": True})
        self.assertEqual(self.calls, [{
            "business_id": 73,
            "name": "New name",
            "number": "",
            "address": "Main Street",
            "currency_code": "EUR",
        }])

    def test_client_cannot_select_tenant_or_submit_logo_or_extra_fields(self):
        for payload in (
            {"business_id": 999, "name": "Injected"},
            {"logo_path": "uploads/evil.png"},
            {"role": "OWNER", "name": "Injected"},
            {},
        ):
            with self.subTest(payload=payload), self.assertRaises(CapabilityError):
                self.validator.validate(payload, INPUT_SCHEMA)

    def test_field_bounds_and_name_validation(self):
        for payload in (
            {"name": " "},
            {"name": "x" * 256},
            {"number": "x" * 21},
            {"address": "x" * 2001},
        ):
            with self.subTest(payload=payload), self.assertRaises(CapabilityError):
                self.validator.validate(payload, INPUT_SCHEMA)
        self.validator.validate({"name": "Valid"}, INPUT_SCHEMA)
        self.validator.validate({"number": ""}, INPUT_SCHEMA)
        self.validator.validate({"currency_code": "EUR"}, INPUT_SCHEMA)
        with self.assertRaises(CapabilityError):
            self.validator.validate({"currency_code": "ZZZ"}, INPUT_SCHEMA)

    def test_missing_business_is_safe_and_does_not_expose_storage_fields(self):
        class Missing:
            def execute(self, **_kwargs):
                raise BusinessProfileNotFoundError()

        definition = build_business_profile_update_capability_registry(use_case=Missing()).resolve(
            "businesses.update_profile", VERSION
        )
        with self.assertRaises(CapabilityError) as raised:
            definition.handler({"name": "New"}, context())
        self.assertEqual(raised.exception.code, "BUSINESS_NOT_FOUND")
        self.validator.validate({"business_id": 73, "updated": True}, OUTPUT_SCHEMA)
