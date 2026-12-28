from unittest import TestCase
from unittest.mock import Mock

from accounts.capabilities.employee_deactivation import (
    DISCLOSURE_PURPOSE, INPUT_SCHEMA, OUTPUT_SCHEMA, VERSION,
    build_employee_deactivation_capability_registry,
)
from capabilities.schema_validation import JsonSchema202012Validator
from capabilities.types import (
    ActorContext, ActorType, CapabilityError, ConfirmationMode, Effect,
    ExecutionContext, IdempotencyMode, OperationEvidence, Risk, TenantContext, TenantMode,
)


class EmployeeDeactivationCapabilityTests(TestCase):
    def setUp(self):
        self.service = Mock()
        self.service.execute.return_value = 81
        self.definition = build_employee_deactivation_capability_registry(service=self.service).resolve("employees.deactivate", VERSION)
        self.context = ExecutionContext(
            actor=ActorContext(actor_type=ActorType.RESTAURANT_MEMBER, actor_id="42", permissions=frozenset({"employees.deactivate"})),
            tenant=TenantContext(business_id="73"), channel="mcp",
            disclosure_purpose=DISCLOSURE_PURPOSE, request_id="r1", correlation_id="c1",
        )
        self.confirmed = ExecutionContext(
            actor=self.context.actor, tenant=self.context.tenant, channel="mcp_confirmation",
            disclosure_purpose=DISCLOSURE_PURPOSE, request_id="r2", correlation_id="c2",
            idempotency_key="confirmation:test",
            confirmation=OperationEvidence(
                capability_id="employees.deactivate", version=VERSION, input_digest="0" * 64,
                actor_id="42", business_id="73", verified_by_actor_id="42",
                expected_membership_active=True, expected_current_role_id=4,
            ),
        )

    def test_high_risk_explicit_confirmation_tenant_write(self):
        self.assertEqual(self.definition.tenant_mode, TenantMode.REQUIRED)
        self.assertEqual(self.definition.effect, Effect.WRITE)
        self.assertEqual(self.definition.risk, Risk.HIGH)
        self.assertEqual(self.definition.confirmation, ConfirmationMode.EXPLICIT_USER)
        self.assertEqual(self.definition.idempotency, IdempotencyMode.REQUIRED)
        self.assertEqual(self.definition.availability.value, "confirmation_only")

    def test_uses_trusted_context_and_bound_membership_snapshot(self):
        result = self.definition.handler({"membership_id": 81}, self.confirmed)
        self.assertEqual(result, {"membership_id": 81, "deactivated": True})
        self.service.execute.assert_called_once_with(
            actor_id=42, business_id=73, membership_id=81, expected_current_role_id=4,
        )

    def test_requires_owner_permission_and_confirmation_evidence(self):
        with self.assertRaises(CapabilityError):
            self.definition.preflight_handler({"membership_id": 81}, ExecutionContext(
                actor=ActorContext(actor_type=ActorType.RESTAURANT_MEMBER, actor_id="42", permissions=frozenset()),
                tenant=TenantContext(business_id="73"), channel="mcp",
                disclosure_purpose=DISCLOSURE_PURPOSE, request_id="r3", correlation_id="c3",
            ))
        with self.assertRaises(CapabilityError):
            self.definition.handler({"membership_id": 81}, self.context)
        self.service.execute.assert_not_called()

    def test_closed_payload_schemas(self):
        validator = JsonSchema202012Validator()
        validator.validate({"membership_id": 81}, INPUT_SCHEMA)
        validator.validate({"membership_id": 81, "deactivated": True}, OUTPUT_SCHEMA)
        for payload in ({"membership_id": True}, {"membership_id": 81, "business_id": 73}, {}):
            with self.subTest(payload=payload), self.assertRaises(Exception):
                validator.validate(payload, INPUT_SCHEMA)
