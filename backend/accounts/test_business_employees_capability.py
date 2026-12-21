from types import SimpleNamespace
from unittest import TestCase

from accounts.application.list_business_employees import BusinessEmployeesAccessDenied
from accounts.capabilities.business_employees import (
    DISCLOSURE_PURPOSE,
    INPUT_SCHEMA,
    OUTPUT_SCHEMA,
    VERSION,
    build_business_employees_capability_registry,
)
from capabilities.schema_validation import JsonSchema202012Validator
from capabilities.types import (
    ActorContext, ActorType, CapabilityError, Effect, ExecutionContext,
    IdempotencyMode, Risk, TenantContext, TenantMode,
)


def make_context(actor_id="7", business_id="12"):
    return ExecutionContext(
        actor=ActorContext(actor_type=ActorType.RESTAURANT_MEMBER, actor_id=actor_id, permissions=frozenset()),
        tenant=TenantContext(business_id=business_id),
        channel="mcp",
        disclosure_purpose=DISCLOSURE_PURPOSE,
        request_id="request-1",
        correlation_id="correlation-1",
    )


class FakeListBusinessEmployees:
    def __init__(self):
        self.calls = []

    def execute(self, *, actor_id, business_id, page=1, page_size=50):
        self.calls.append((actor_id, business_id, page, page_size))
        return (SimpleNamespace(
            membership_id=9, display_name="Sam", role_name="Cashier", role_code="CASHIER"
        ),), False


class BusinessEmployeesCapabilityTests(TestCase):
    def setUp(self):
        self.service = FakeListBusinessEmployees()
        self.definition = build_business_employees_capability_registry(
            service=self.service
        ).resolve("employees.list", VERSION)
        self.validator = JsonSchema202012Validator()

    def test_is_tenant_scoped_read_only_low_risk(self):
        self.assertEqual(self.definition.tenant_mode, TenantMode.REQUIRED)
        self.assertEqual(self.definition.effect, Effect.READ)
        self.assertEqual(self.definition.risk, Risk.LOW)
        self.assertEqual(self.definition.idempotency, IdempotencyMode.NOT_APPLICABLE)

    def test_uses_trusted_actor_and_tenant_and_returns_minimized_fields(self):
        result = self.definition.handler({"page": 2, "page_size": 10}, make_context())
        self.assertEqual(self.service.calls, [(7, 12, 2, 10)])
        self.assertEqual(result, {
            "page": 2,
            "page_size": 10,
            "has_more": False,
            "employees": [{
                "membership_id": 9,
                "name": "Sam",
                "role_name": "Cashier",
                "role_code": "CASHIER",
            }],
        })
        self.validator.validate(result, OUTPUT_SCHEMA)

    def test_client_cannot_select_user_business_or_membership(self):
        for payload in ({"business_id": 999}, {"user_id": 8}, {"membership_id": 9}, {"role_id": 3}):
            with self.subTest(payload=payload), self.assertRaises(Exception):
                self.validator.validate(payload, INPUT_SCHEMA)

    def test_invalid_context_is_rejected(self):
        with self.assertRaises(CapabilityError):
            self.definition.handler({}, make_context(actor_id=None))
        with self.assertRaises(CapabilityError):
            self.definition.handler({}, make_context(business_id=None))

    def test_rbac_denial_is_mapped_to_safe_capability_error(self):
        class Denied:
            def execute(self, **kwargs):
                raise BusinessEmployeesAccessDenied()
        definition = build_business_employees_capability_registry(
            service=Denied()
        ).resolve("employees.list", VERSION)
        with self.assertRaises(CapabilityError) as raised:
            definition.handler({}, make_context())
        self.assertEqual(raised.exception.code, "PERMISSION_DENIED")
