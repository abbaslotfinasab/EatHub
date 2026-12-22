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
        self.definition = build_employee_deactivation_capability_registry(
            use_case=self.service
        ).resolve("employees.deactivate", VERSION)
        self.context = ExecutionContext(
            actor=ActorContext(
                actor_type=ActorType.RESTAURANT_MEMBER,
                actor_id="42",
                permissions=frozenset({"employees.manage"}),
            ),
            tenant=TenantContext(business_id="73"),
            channel="mcp",
            disclosure_purpose=DISCLOSURE_PURPOSE,
            request_id="request-deactivate-1",
            correlation_id="correlation-deactivate-1",
            idempotency_key="confirmation:1:opaque",
            confirmation=OperationEvidence(
                capability_id="employees.deactivate",
                version=VERSION,
                input_digest="0" * 64,
                actor_id="42",
                business_id="73",
                expected_membership_active=True,
                expected_current_role_id=4,
            ),
        )
        self.validator = JsonSchema202012Validator()

    def test_is_high_risk_confirmed_idempotent_tenant_write(self):
        self.assertEqual(self.definition.tenant_mode, TenantMode.REQUIRED)
        self.assertEqual(self.definition.effect, Effect.WRITE)
        self.assertEqual(self.definition.risk, Risk.HIGH)
        self.assertEqual(self.definition.confirmation, ConfirmationMode.EXPLICIT_USER)
        self.assertEqual(self.definition.idempotency, IdempotencyMode.REQUIRED)
        self.assertEqual(self.definition.availability.value, "confirmation_only")

    def test_uses_only_trusted_actor_tenant_and_confirmation_evidence(self):
        result = self.definition.handler({"membership_id": 81}, self.context)
        self.assertEqual(result, {"membership_id": 81, "deactivated": True})
        self.service.execute.assert_called_once_with(
            actor_id=42, business_id=73, membership_id=81, expected_active=True,
            expected_current_role_id=4,
        )

    def test_requires_live_owner_permission_and_confirmation(self):
        context = ExecutionContext(
            actor=ActorContext(
                actor_type=ActorType.RESTAURANT_MEMBER,
                actor_id="42",
                permissions=frozenset(),
            ),
            tenant=TenantContext(business_id="73"),
            channel="mcp",
            disclosure_purpose=DISCLOSURE_PURPOSE,
            request_id="request-denied",
            correlation_id="correlation-denied",
        )
        with self.assertRaises(CapabilityError) as raised:
            self.definition.handler({"membership_id": 81}, context)
        self.assertEqual(raised.exception.code, "PERMISSION_DENIED")
        self.service.execute.assert_not_called()

    def test_closed_input_and_output_schemas(self):
        self.validator.validate({"membership_id": 81}, INPUT_SCHEMA)
        self.validator.validate({"membership_id": 81, "deactivated": True}, OUTPUT_SCHEMA)
        for payload in (
            {"membership_id": 81, "business_id": 73},
            {"membership_id": True},
            {},
        ):
            with self.subTest(payload=payload), self.assertRaises(Exception):
                self.validator.validate(payload, INPUT_SCHEMA)
