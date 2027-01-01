from types import SimpleNamespace
from unittest import TestCase

from accounts.application.list_invitable_roles import InvitableRolesAccessDenied
from accounts.capabilities.invitable_roles import DISCLOSURE_PURPOSE, INPUT_SCHEMA, OUTPUT_SCHEMA, VERSION, build_invitable_roles_capability_registry
from capabilities.schema_validation import JsonSchema202012Validator
from capabilities.types import ActorContext, ActorType, CapabilityError, ExecutionContext, TenantContext


def make_context(actor_id="7", business_id="12"):
    return ExecutionContext(
        actor=ActorContext(actor_type=ActorType.RESTAURANT_MEMBER, actor_id=actor_id, permissions=frozenset()),
        tenant=TenantContext(business_id=business_id), channel="mcp", disclosure_purpose=DISCLOSURE_PURPOSE,
        request_id="request-1", correlation_id="correlation-1",
    )


class FakeService:
    def __init__(self):
        self.calls = []
    def execute(self, **kwargs):
        self.calls.append(kwargs)
        return (SimpleNamespace(role_id=3, name="Cashier", code="CASHIER"),), False


class InvitableRolesCapabilityTests(TestCase):
    def setUp(self):
        self.service = FakeService()
        self.definition = build_invitable_roles_capability_registry(service=self.service).resolve(
            "businesses.list_invitable_roles", VERSION
        )
        self.validator = JsonSchema202012Validator()

    def test_trusted_actor_and_tenant_are_used_and_output_is_minimal(self):
        result = self.definition.handler({"page": 2, "page_size": 10}, make_context())
        self.assertEqual(self.service.calls, [{"actor_id": 7, "business_id": 12, "page": 2, "page_size": 10}])
        self.assertEqual(result, {
            "roles": [{"role_id": 3, "name": "Cashier", "code": "CASHIER"}],
            "page": 2, "page_size": 10, "has_more": False,
        })
        self.validator.validate(result, OUTPUT_SCHEMA)

    def test_client_cannot_select_business_role_or_actor(self):
        for payload in ({"business_id": 999}, {"role_id": 1}, {"user_id": 9}, {"actor_id": "9"}):
            with self.subTest(payload=payload), self.assertRaises(Exception):
                self.validator.validate(payload, INPUT_SCHEMA)

    def test_invalid_context_is_rejected(self):
        with self.assertRaises(CapabilityError):
            self.definition.handler({}, make_context(actor_id=None))
        with self.assertRaises(CapabilityError):
            self.definition.handler({}, make_context(business_id=None))

    def test_owner_denial_is_mapped_to_permission_denied(self):
        class Denied:
            def execute(self, **kwargs):
                raise InvitableRolesAccessDenied()
        definition = build_invitable_roles_capability_registry(service=Denied()).resolve(
            "businesses.list_invitable_roles", VERSION
        )
        with self.assertRaises(CapabilityError) as caught:
            definition.handler({}, make_context())
        self.assertEqual(caught.exception.code, "PERMISSION_DENIED")
