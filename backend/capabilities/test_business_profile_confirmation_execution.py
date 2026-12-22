from django.test import TestCase

from accounts.capabilities.business_profile_update import (
    DISCLOSURE_PURPOSE,
    RBAC_PERMISSION,
    VERSION,
    build_business_profile_update_capability_registry,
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
    CapabilityError,
    ExecutionContext,
    TenantContext,
    payload_digest,
)


class AllowRateLimit:
    def check(self, **_kwargs):
        return None


class BusinessProfileConfirmationExecutionTests(TestCase):
    def setUp(self):
        self.calls = []
        self.registry = build_business_profile_update_capability_registry(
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
        self.payload = {"name": "New EatHub Name", "address": "New Street", "currency_code": "EUR"}
        self.locator, self.challenge = self.evidence.issue(
            capability_id="businesses.update_profile",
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
            request_id="request-1",
            correlation_id="correlation-1",
            idempotency_key=self.challenge.idempotency_key,
        )

    def execute(self, context=None):
        return self.executor.execute(
            dispatcher=self.dispatcher,
            locator=self.locator,
            capability_id="businesses.update_profile",
            version=VERSION,
            input_data=self.payload,
            context=context or self.context,
        )

    def test_confirmed_update_commits_and_retry_replays_without_second_domain_write(self):
        first = self.execute()
        retry_context = ExecutionContext(
            actor=self.actor,
            tenant=self.tenant,
            channel="mcp_confirmation",
            disclosure_purpose=DISCLOSURE_PURPOSE,
            request_id="request-retry",
            correlation_id="correlation-retry",
            idempotency_key=self.challenge.idempotency_key,
        )
        second = self.execute(context=retry_context)
        self.assertEqual(first.data, {"business_id": 73, "updated": True})
        self.assertEqual(second.data, first.data)
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(self.calls, [{
            "business_id": 73,
            "name": "New EatHub Name",
            "address": "New Street",
            "currency_code": "EUR",
        }])
        self.challenge.refresh_from_db()
        self.assertEqual(self.challenge.status, ConfirmationChallenge.Status.CONSUMED)
        self.assertEqual(AuditEvent.objects.filter(outcome="success").count(), 2)

    def test_current_owner_permission_is_rechecked_before_execution(self):
        revoked_actor = ActorContext(
            actor_type=ActorType.RESTAURANT_MEMBER,
            actor_id="41",
            permissions=frozenset(),
        )
        revoked_context = ExecutionContext(
            actor=revoked_actor,
            tenant=self.tenant,
            channel="mcp_confirmation",
            disclosure_purpose=DISCLOSURE_PURPOSE,
            request_id="request-denied",
            correlation_id="correlation-denied",
            idempotency_key=self.challenge.idempotency_key,
        )
        with self.assertRaises(CapabilityError) as raised:
            self.execute(context=revoked_context)
        self.assertEqual(raised.exception.code, "PERMISSION_DENIED")
        self.assertEqual(self.calls, [])
        self.challenge.refresh_from_db()
        self.assertEqual(self.challenge.status, ConfirmationChallenge.Status.APPROVED)
        self.assertEqual(
            AuditEvent.objects.filter(
                correlation_id="correlation-denied",
                outcome="denied",
            ).count(),
            1,
        )
