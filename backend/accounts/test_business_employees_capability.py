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
    ActorContext,
    ActorType,
    CapabilityError,
    Effect,
    ExecutionContext,
    Risk,
    TenantContext,
    TenantMode,
)


def make_context(actor_id="7", business_id="12"):
    return ExecutionContext(
        actor=ActorContext(
            actor_type=ActorType.RESTAURANT_MEMBER,
            actor_id=actor_id,
            permissions=frozenset(),
        ),
        tenant=TenantContext(business_id=business_id),
        channel="mcp",
        disclosure_purpose=DISCLOSURE_PURPOSE,
        request_id="request-1",
        correlation_id="correlation-1",
    )


class FakeService:
    def __init__(self):
        self.calls = []

    def execute(self, **kwargs):
        self.calls.append(kwargs)
        return (SimpleNamespace(
            membership_id=5, display_name="Sam", role_name="Cashier", role_code="CASHIER",
        ),), False


class BusinessEmployeesCapabilityTests(TestCase):
    def setUp(self):
        self.service = FakeService()
        self.definition = build_business_employees_capability_registry(
            service=self.service,
        ).resolve("employees.list", VERSION)
        self.validator = JsonSchema202012Validator()

    def test_is_tenant_scoped_read_only_capability(self):
        self.assertEqual(
            self.definition.allowed_actor_types,
            frozenset({ActorType.RESTAURANT_MEMBER}),
        )
        self.assertEqual(self.definition.tenant_mode, TenantMode.REQUIRED)
        self.assertEqual(self.definition.effect, Effect.READ)
        self.assertEqual(self.definition.risk, Risk.LOW)

    def test_uses_trusted_actor_and_tenant_and_minimal_output(self):
        result = self.definition.handler({"page": 2, "page_size": 10}, make_context())
        self.assertEqual(self.service.calls, [{
            "actor_id": 7, "business_id": 12, "page": 2, "page_size": 10,
        }])
        self.assertEqual(result, {
            "employees": [{
                "membership_id": 5, "display_name": "Sam",
                "role_name": "Cashier", "role_code": "CASHIER",
            }],
            "page": 2, "page_size": 10, "has_more": False,
        })
        self.validator.validate(result, OUTPUT_SCHEMA)
        for forbidden in ("email", "phone", "user_id"):
            self.assertNotIn(forbidden, result["employees"][0])

    def test_client_cannot_select_actor_or_tenant(self):
        for payload in (
            {"user_id": 9}, {"business_id": 99}, {"tenant_id": 99},
            {"actor_id": "9"}, {"membership_id": 99}, {"role_id": 1},
        ):
            with self.subTest(payload=payload), self.assertRaises(Exception):
                self.validator.validate(payload, INPUT_SCHEMA)

    def test_invalid_context_and_page_are_rejected(self):
        with self.assertRaises(CapabilityError):
            self.definition.handler({}, make_context(actor_id=None))
        with self.assertRaises(CapabilityError):
            self.definition.handler({}, make_context(business_id=None))
        with self.assertRaises(CapabilityError):
            self.definition.handler({"page": True}, make_context())

    def test_access_denial_is_mapped_to_permission_denied(self):
        class Denied:
            def execute(self, **kwargs):
                raise BusinessEmployeesAccessDenied()
        definition = build_business_employees_capability_registry(
            service=Denied(),
        ).resolve("employees.list", VERSION)
        with self.assertRaises(CapabilityError) as caught:
            definition.handler({}, make_context())
        self.assertEqual(caught.exception.code, "PERMISSION_DENIED")
