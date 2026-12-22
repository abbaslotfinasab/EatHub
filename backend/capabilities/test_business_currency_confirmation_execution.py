from django.test import TestCase

from accounts.capabilities.business_currency_update import (
    DISCLOSURE_PURPOSE,
    RBAC_PERMISSION,
    VERSION,
    build_business_currency_update_capability_registry,
)
from capabilities.confirmation import ConfirmationEvidenceService
from capabilities.confirmation_execution import DjangoConfirmationExecutor
from capabilities.dispatcher import CapabilityDispatcher
from capabilities.django_adapters import DjangoAtomicUnitOfWork, DjangoAuditSink, DjangoIdempotencyStore
from capabilities.models import AuditEvent, ConfirmationChallenge
from capabilities.policy import CapabilityPolicy
from capabilities.schema_validation import JsonSchema202012Validator
from capabilities.types import (
    ActorContext,
    ActorType,
    ExecutionContext,
    TenantContext,
    payload_digest,
)


class AllowRateLimit:
    def check(self, **_kwargs):
        return None


class BusinessCurrencyConfirmationExecutionTests(TestCase):
    def setUp(self):
        self.calls = []
        self.registry = build_business_currency_update_capability_registry(
            use_case=type("UseCase", (), {
                "execute": lambda _self, **kwargs: self.calls.append(kwargs),
            })(),
        )
        self.audit = DjangoAuditSink()
        self.dispatcher = CapabilityDispatcher(
            registry=self.registry,
            validator=JsonSchema202012Validator(),
            policy=CapabilityPolicy(),
            audit_sink=self.audit,
            rate_limiter=AllowRateLimit(),
            idempotency_store=DjangoIdempotencyStore(),
            atomic_unit_of_work=DjangoAtomicUnitOfWork(),
        )
        self.evidence = ConfirmationEvidenceService()
        self.executor = DjangoConfirmationExecutor(evidence_service=self.evidence)
        self.actor = ActorContext(
            actor_type=ActorType.RESTAURANT_MEMBER,
            actor_id="41",
            permissions=frozenset({RBAC_PERMISSION}),
        )
        self.tenant = TenantContext(business_id="73")
        self.payload = {"currency_code": "EUR"}
        self.locator, self.challenge = self.evidence.issue(
            capability_id="businesses.update_currency",
            version=VERSION,
            input_digest=payload_digest(self.payload),
            execution_payload=self.payload,
            actor=self.actor,
            tenant=self.tenant,
        )
        self.evidence.approve(
            locator=self.locator,
            authenticated_actor=self.actor,
            tenant=self.tenant,
        )
        self.context = ExecutionContext(
            actor=self.actor,
            tenant=self.tenant,
            channel="mcp_confirmation",
            disclosure_purpose=DISCLOSURE_PURPOSE,
            request_id="currency-request",
            correlation_id="currency-correlation",
            idempotency_key=self.challenge.idempotency_key,
        )

    def execute(self):
        return self.executor.execute(
            dispatcher=self.dispatcher,
            locator=self.locator,
            capability_id="businesses.update_currency",
            version=VERSION,
            input_data=self.payload,
            context=self.context,
        )

    def test_confirmed_currency_update_is_atomic_and_retry_safe(self):
        first = self.execute()
        second = self.execute()
        self.assertEqual(first.data, {"business_id": 73, "updated": True})
        self.assertEqual(second.data, first.data)
        self.assertEqual(self.calls, [{"business_id": 73, "currency_code": "EUR"}])
        self.challenge.refresh_from_db()
        self.assertEqual(self.challenge.status, ConfirmationChallenge.Status.CONSUMED)
        self.assertEqual(AuditEvent.objects.filter(outcome="success").count(), 2)
