from types import SimpleNamespace
from unittest import TestCase

from accounts.capabilities.business_onboarding import (
    DISCLOSURE_PURPOSE,
    RATE_LIMIT_CLASS,
    VERSION,
    build_business_onboarding_capability_registry,
)
from capabilities.schema_validation import JsonSchema202012Validator
from capabilities.policy import CapabilityPolicy
from capabilities.types import (
    ActorContext,
    ActorType,
    CapabilityError,
    Effect,
    ExecutionContext,
    IdempotencyMode,
    TenantContext,
    TenantMode,
)


class FakeCreateBusiness:
    def __init__(self):
        self.calls = []

    def execute(self, **kwargs):
        self.calls.append(kwargs)
        return SimpleNamespace(business_id=73, business_name=kwargs["name"])


def context(*, actor_id="41"):
    return ExecutionContext(
        actor=ActorContext(actor_type=ActorType.RESTAURANT_MEMBER, actor_id=actor_id),
        tenant=TenantContext(),
        channel="mcp",
        disclosure_purpose=DISCLOSURE_PURPOSE,
        request_id="request-1",
        correlation_id="correlation-1",
        idempotency_key="onboard-once",
    )


class BusinessOnboardingCapabilityTests(TestCase):
    def setUp(self):
        self.use_case = FakeCreateBusiness()
        self.registry = build_business_onboarding_capability_registry(use_case=self.use_case)
        self.definition = self.registry.resolve("businesses.create", VERSION)
        self.validator = JsonSchema202012Validator()

    def test_publishes_one_authenticated_account_onboarding_write(self):
        self.assertEqual(len(self.registry.definitions()), 1)
        self.assertEqual(self.definition.allowed_actor_types, frozenset({ActorType.RESTAURANT_MEMBER}))
        self.assertEqual(self.definition.tenant_mode, TenantMode.PUBLIC)
        self.assertEqual(self.definition.effect, Effect.WRITE)
        self.assertEqual(self.definition.idempotency, IdempotencyMode.REQUIRED)
        self.assertEqual(self.definition.required_scopes, frozenset())
        self.assertEqual(self.definition.allowed_disclosure_purposes, frozenset({DISCLOSURE_PURPOSE}))
        self.assertEqual(self.definition.rate_limit_class, RATE_LIMIT_CLASS)

    def test_tenantless_account_policy_does_not_require_restaurant_rbac(self):
        # The dedicated OAuth business:create scope is enforced separately by
        # the MCP adapter; a PUBLIC account context has no tenant RBAC grants.
        CapabilityPolicy().authorize(
            self.definition,
            context(),
            {"name": "Cafe", "default_currency": "GBP"},
        )

    def test_uses_only_authenticated_actor_and_delegates_to_canonical_use_case(self):
        output = self.definition.handler(
            {"name": "  EatHub Cafe  ", "number": " 123 ", "address": " Main Street ", "default_currency": "GBP"},
            context(actor_id="52"),
        )
        self.assertEqual(output, {
            "created": True,
            "business_id": 73,
            "business_name": "EatHub Cafe",
        })
        self.assertEqual(self.use_case.calls, [{
            "user_id": 52,
            "name": "EatHub Cafe",
            "number": "123",
            "address": "Main Street",
            "logo": None,
            "default_currency": "GBP",
        }])
        self.validator.validate(output, self.definition.output_schema)

    def test_client_cannot_supply_user_or_business_identity(self):
        self.assertEqual(
            set(self.definition.input_schema["properties"]),
            {"name", "number", "address", "default_currency"},
        )
        self.assertFalse(self.definition.input_schema["additionalProperties"])
        with self.assertRaises(CapabilityError):
            self.validator.validate(
                {"name": "Cafe", "default_currency": "GBP", "user_id": 999, "business_id": 999},
                self.definition.input_schema,
            )
        self.assertEqual(self.use_case.calls, [])

    def test_rejects_missing_or_invalid_authenticated_actor(self):
        for actor_id in (None, "", "0", "not-a-user"):
            with self.subTest(actor_id=actor_id):
                with self.assertRaises(CapabilityError):
                    self.definition.handler({"name": "Cafe", "default_currency": "GBP"}, context(actor_id=actor_id))
        self.assertEqual(self.use_case.calls, [])

    def test_rejects_unknown_iso_currency_code(self):
        with self.assertRaises(CapabilityError):
            self.definition.handler({"name": "Cafe", "default_currency": "ZZZ"}, context())
        self.assertEqual(self.use_case.calls, [])

    def test_rejects_whitespace_only_business_name(self):
        with self.assertRaises(CapabilityError):
            self.definition.handler({"name": "   ", "default_currency": "GBP"}, context())
        self.assertEqual(self.use_case.calls, [])
