from types import SimpleNamespace
from unittest import TestCase

from accounts.application.list_invitable_roles import InvitableRolesAccessDenied
from accounts.capabilities.invitable_roles import (
    DISCLOSURE_PURPOSE,
    INPUT_SCHEMA,
    OUTPUT_SCHEMA,
    VERSION,
    build_invitable_roles_capability_registry,
)
from capabilities.schema_validation import JsonSchema202012Validator
from capabilities.types import (
    ActorContext,
    ActorType,
    CapabilityError,
    Effect,
    ExecutionContext,
    IdempotencyMode,
    Risk,
    TenantContext,
    TenantMode,
)


def make_context(*, actor_id="7", business_id="12"):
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


class FakeListInvitableRoles:
    def __init__(self):
        self.calls = []
        self.rows = (SimpleNamespace(role_id=3, name="Cashier", code="CASHIER"),)

    def execute(self, *, actor_id, business_id, page=1, page_size=50):
        self.calls.append((actor_id, business_id, page, page_size))
        return self.rows, False


class InvitableRolesCapabilityTests(TestCase):
    def setUp(self):
        self.service = FakeListInvitableRoles()
        self.definition = build_invitable_roles_capability_registry(
            service=self.service
        ).resolve("businesses.list_invitable_roles", VERSION)
        self.validator = JsonSchema202012Validator()

    def test_is_tenant_scoped_read_only_capability(self):
        self.assertEqual(self.definition.tenant_mode, TenantMode.REQUIRED)
        self.assertEqual(self.definition.effect, Effect.READ)
        self.assertEqual(self.definition.risk, Risk.LOW)
        self.assertEqual(self.definition.required_scopes, frozenset())
        self.assertEqual(self.definition.idempotency, IdempotencyMode.NOT_APPLICABLE)

    def test_uses_only_trusted_actor_and_tenant_context(self):
        result = self.definition.handler({}, make_context())
        self.assertEqual(self.service.calls, [(7, 12, 1, 50)])
        self.assertEqual(result, {
            "page": 1,
            "page_size": 50,
            "has_more": False,
            "roles": [{"role_id": 3, "name": "Cashier", "code": "CASHIER"}],
        })
        self.validator.validate(result, OUTPUT_SCHEMA)

    def test_rejects_client_selected_role_or_business(self):
        for payload in ({"business_id": 999}, {"role_id": 1}, {"user_id": 99}):
            with self.subTest(payload=payload), self.assertRaises(CapabilityError):
                self.validator.validate(payload, INPUT_SCHEMA)

    def test_invalid_actor_or_tenant_is_rejected(self):
        with self.assertRaises(CapabilityError):
            self.definition.handler({}, make_context(actor_id=None))
        with self.assertRaises(CapabilityError):
            self.definition.handler({}, make_context(business_id=None))

    def test_application_owner_denial_is_mapped_safely(self):
        class Denied:
            def execute(self, *, actor_id, business_id, page=1, page_size=50):
                raise InvitableRolesAccessDenied()

        definition = build_invitable_roles_capability_registry(
            service=Denied()
        ).resolve("businesses.list_invitable_roles", VERSION)
        with self.assertRaises(CapabilityError) as raised:
            definition.handler({}, make_context())
        self.assertEqual(raised.exception.code, "PERMISSION_DENIED")
