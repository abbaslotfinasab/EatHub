from dataclasses import replace
from datetime import datetime, timedelta, timezone
from unittest import TestCase

from capabilities.registry import CapabilityRegistry
from capabilities.types import (
    ActorContext,
    ActorType,
    Availability,
    ConfirmationMode,
    CapabilityError,
    Effect,
    ExecutionContext,
    IdempotencyMode,
    OperationEvidence,
    payload_digest,
    Risk,
    TenantContext,
)
from tax_policy.application.publication import (
    ExecutedTaxPolicyConfirmation,
    PreparedTaxPolicyConfirmation,
)
from tax_policy.capabilities.lifecycle import (
    build_execute_tax_policy_confirmation_capability,
    build_prepare_tax_policy_confirmation_capability,
    register_tax_policy_lifecycle_capabilities,
)


class FakePrepareUseCase:
    def __init__(self):
        self.kwargs = None

    def execute(self, **kwargs):
        self.kwargs = kwargs
        return PreparedTaxPolicyConfirmation(
            confirmation_id=91,
            action=kwargs["action"],
            policy_version_id=kwargs["policy_version_id"],
            expires_at=kwargs["now"] + timedelta(minutes=5),
        )


class FakeExecuteUseCase:
    def __init__(self):
        self.kwargs = None

    def execute(self, **kwargs):
        self.kwargs = kwargs
        return ExecutedTaxPolicyConfirmation(
            policy_version_id=9,
            business_id=17,
            action=kwargs["action"],
            status="published" if kwargs["action"] == "publish" else "retired",
            revision=3,
            effective_from=datetime(2026, 12, 1, tzinfo=timezone.utc),
            effective_to=None,
            replayed=False,
        )


def member_context(*, confirmation=None, idempotency_key="trusted-key-1"):
    return ExecutionContext(
        actor=ActorContext(
            actor_type=ActorType.RESTAURANT_MEMBER,
            actor_id="23",
            permissions=frozenset({"tax.policy.publish"}),
        ),
        tenant=TenantContext(business_id="17"),
        channel="mcp",
        disclosure_purpose="restaurant_tax_policy_management",
        request_id="request-1",
        correlation_id="correlation-1",
        idempotency_key=idempotency_key,
        confirmation=confirmation,
    )


class TaxPolicyLifecycleCapabilityTests(TestCase):
    def test_prepare_capability_uses_trusted_actor_tenant_and_idempotency_context(self):
        use_case = FakePrepareUseCase()
        definition = build_prepare_tax_policy_confirmation_capability(use_case=use_case)
        self.assertEqual(definition.availability, Availability.IMPLEMENTED)
        self.assertEqual(definition.effect, Effect.WRITE)
        self.assertEqual(definition.confirmation, ConfirmationMode.NONE)
        self.assertEqual(definition.idempotency, IdempotencyMode.REQUIRED)
        self.assertEqual(definition.risk, Risk.MEDIUM)
        self.assertIn("tax.policy.publish", definition.required_scopes)
        payload = {
            "action": "publish",
            "policy_version_id": 9,
            "expected_revision": 2,
            "expected_digest": "a" * 64,
            "effective_to": None,
        }

        output = definition.handler(payload, member_context())

        self.assertEqual(output["confirmation_id"], 91)
        self.assertEqual(output["idempotency_key"], "trusted-key-1")
        self.assertEqual(use_case.kwargs["business_id"], 17)
        self.assertEqual(use_case.kwargs["actor_id"], 23)
        self.assertEqual(use_case.kwargs["idempotency_key"], "trusted-key-1")

    def test_prepare_retirement_requires_explicit_timezone_aware_boundary(self):
        use_case = FakePrepareUseCase()
        definition = build_prepare_tax_policy_confirmation_capability(use_case=use_case)
        payload = {
            "action": "retire",
            "policy_version_id": 9,
            "expected_revision": 2,
            "expected_digest": "a" * 64,
            "effective_to": "2026-12-31T23:00:00Z",
        }
        definition.handler(payload, member_context())
        self.assertEqual(
            use_case.kwargs["requested_effective_to"],
            datetime(2026, 12, 31, 23, 0, tzinfo=timezone.utc),
        )

    def test_execute_capability_is_high_risk_and_requires_explicit_confirmation(self):
        use_case = FakeExecuteUseCase()
        definition = build_execute_tax_policy_confirmation_capability(use_case=use_case)
        self.assertEqual(definition.availability, Availability.IMPLEMENTED)
        self.assertEqual(definition.effect, Effect.WRITE)
        self.assertEqual(definition.risk, Risk.HIGH)
        self.assertEqual(definition.confirmation, ConfirmationMode.EXPLICIT_USER)
        self.assertEqual(definition.idempotency, IdempotencyMode.SERVER_DEDUPLICATED)
        payload = {
            "action": "publish",
            "confirmation_id": 91,
        }
        with self.assertRaises(CapabilityError) as denied:
            definition.handler(payload, member_context())
        self.assertEqual(denied.exception.code, "CONFIRMATION_REQUIRED")

        context = member_context()
        evidence = OperationEvidence(
            capability_id="tax_policy.execute_lifecycle_confirmation",
            version="1.0.0",
            input_digest=payload_digest(payload),
            actor_id="23",
            business_id="17",
            verified_by_actor_id="23",
        )
        context = replace(context, confirmation=evidence)

        output = definition.handler(payload, context)

        self.assertEqual(output["status"], "published")
        self.assertEqual(use_case.kwargs["business_id"], 17)
        self.assertEqual(use_case.kwargs["actor_id"], 23)
        self.assertEqual(use_case.kwargs["confirmation_id"], 91)

    def test_registry_registration_is_explicit_and_contains_only_two_lifecycle_tools(self):
        registry = register_tax_policy_lifecycle_capabilities(
            CapabilityRegistry(),
            prepare_use_case=FakePrepareUseCase(),
            execute_use_case=FakeExecuteUseCase(),
        )
        self.assertEqual(
            {(item.capability_id, item.version) for item in registry.definitions()},
            {
                ("tax_policy.prepare_lifecycle_confirmation", "1.0.0"),
                ("tax_policy.execute_lifecycle_confirmation", "1.0.0"),
            },
        )

    def test_authority_and_idempotency_fields_are_not_in_client_schemas(self):
        prepare = build_prepare_tax_policy_confirmation_capability(
            use_case=FakePrepareUseCase()
        )
        execute = build_execute_tax_policy_confirmation_capability(
            use_case=FakeExecuteUseCase()
        )
        for definition in (prepare, execute):
            self.assertNotIn("business_id", definition.input_schema["properties"])
            self.assertNotIn("actor_id", definition.input_schema["properties"])
            self.assertNotIn("idempotency_key", definition.input_schema["properties"])
            self.assertNotIn("idempotency_key", definition.input_schema.get("required", []))

        execute = build_execute_tax_policy_confirmation_capability(
            use_case=FakeExecuteUseCase()
        )
        self.assertEqual(execute.input_schema["required"], ["action", "confirmation_id"])
