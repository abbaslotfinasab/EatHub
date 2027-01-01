from django.test import TestCase
from accounts.capabilities.employee_role_update import DISCLOSURE_PURPOSE, VERSION, build_employee_role_update_capability_registry
from capabilities.confirmation import ConfirmationEvidenceService
from capabilities.confirmation_execution import DjangoConfirmationExecutor
from capabilities.dispatcher import CapabilityDispatcher
from capabilities.django_adapters import DjangoAtomicUnitOfWork, DjangoAuditSink, DjangoIdempotencyStore
from capabilities.models import AuditEvent, ConfirmationChallenge
from capabilities.policy import CapabilityPolicy
from capabilities.schema_validation import JsonSchema202012Validator
from capabilities.types import ActorContext, ActorType, ExecutionContext, TenantContext, payload_digest


class AllowRateLimit:
    def check(self, **_kwargs): return None


class EmployeeRoleUpdateExecutionTests(TestCase):
    def setUp(self):
        self.calls = []
        service = type("Service", (), {"execute": lambda _s, **kw: self.calls.append(kw)})()
        registry = build_employee_role_update_capability_registry(service=service)
        self.dispatcher = CapabilityDispatcher(registry=registry, validator=JsonSchema202012Validator(), policy=CapabilityPolicy(), audit_sink=DjangoAuditSink(), rate_limiter=AllowRateLimit(), idempotency_store=DjangoIdempotencyStore(), atomic_unit_of_work=DjangoAtomicUnitOfWork())
        self.evidence = ConfirmationEvidenceService()
        self.executor = DjangoConfirmationExecutor(evidence_service=self.evidence)
        self.actor = ActorContext(actor_type=ActorType.RESTAURANT_MEMBER, actor_id="41", permissions=frozenset({"employees.update"}))
        self.tenant = TenantContext(business_id="73")
        self.payload = {"membership_id": 801, "role_id": 12}
        self.locator, self.challenge = self.evidence.issue(capability_id="employees.update_role", version=VERSION, input_digest=payload_digest(self.payload), execution_payload=self.payload, actor=self.actor, tenant=self.tenant)
        self.evidence.approve(locator=self.locator, authenticated_actor=self.actor, tenant=self.tenant)
        self.context = ExecutionContext(actor=self.actor, tenant=self.tenant, channel="mcp_confirmation", disclosure_purpose=DISCLOSURE_PURPOSE, request_id="r1", correlation_id="c1", idempotency_key=self.challenge.idempotency_key)

    def test_consumes_confirmation_and_retries_without_duplicate_write(self):
        first = self.executor.execute(dispatcher=self.dispatcher, locator=self.locator, capability_id="employees.update_role", version=VERSION, input_data=self.payload, context=self.context)
        second_context = ExecutionContext(actor=self.actor, tenant=self.tenant, channel="mcp_confirmation", disclosure_purpose=DISCLOSURE_PURPOSE, request_id="r2", correlation_id="c2", idempotency_key=self.challenge.idempotency_key)
        second = self.executor.execute(dispatcher=self.dispatcher, locator=self.locator, capability_id="employees.update_role", version=VERSION, input_data=self.payload, context=second_context)
        self.assertEqual(first.data, {"membership_id": 801, "updated": True})
        self.assertEqual(second.data, first.data)
        self.assertEqual(len(self.calls), 1)
        self.challenge.refresh_from_db()
        self.assertEqual(self.challenge.status, ConfirmationChallenge.Status.CONSUMED)
        self.assertEqual(AuditEvent.objects.filter(outcome="success").count(), 2)
