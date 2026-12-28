from django.test import TestCase

from accounts.enums import RoleCode
from accounts.models import Business, Membership, Permission, Role, RolePermission, User
from capabilities.confirmation import ConfirmationEvidenceService
from capabilities.confirmation_execution import DjangoConfirmationExecutor
from capabilities.dispatcher import CapabilityDispatcher
from capabilities.django_adapters import DjangoAtomicUnitOfWork, DjangoAuditSink, DjangoIdempotencyStore
from capabilities.models import AuditEvent, ConfirmationChallenge
from capabilities.policy import CapabilityPolicy
from capabilities.schema_validation import JsonSchema202012Validator
from capabilities.types import ActorContext, ActorType, ExecutionContext, TenantContext, payload_digest
from accounts.capabilities.employee_deactivation import DISCLOSURE_PURPOSE, VERSION, build_employee_deactivation_capability_registry


class AllowRateLimit:
    def check(self, **_kwargs):
        return None


class EmployeeDeactivationExecutionTests(TestCase):
    def setUp(self):
        self.business = Business.objects.create(name="Execute Deactivation Cafe", slug="execute-deactivation-cafe")
        self.owner = User.objects.create_user(email="execute-deactivate-owner@example.test", password="test-password", name="Owner", number="execute-deact-1")
        self.employee = User.objects.create_user(email="execute-deactivate-employee@example.test", password="test-password", name="Ava", number="execute-deact-2")
        self.owner_role = Role.objects.create(business=self.business, name="Owner", code=RoleCode.OWNER, is_system=True)
        self.cashier_role = Role.objects.create(business=self.business, name="Cashier", code=RoleCode.CASHIER, is_system=True)
        Membership.objects.create(user=self.owner, business=self.business, role=self.owner_role, is_active=True)
        self.membership = Membership.objects.create(user=self.employee, business=self.business, role=self.cashier_role, is_active=True)
        permission = Permission.objects.get(code="employees.deactivate")
        RolePermission.objects.get_or_create(role=self.owner_role, permission=permission)

        registry = build_employee_deactivation_capability_registry()
        self.dispatcher = CapabilityDispatcher(
            registry=registry, validator=JsonSchema202012Validator(), policy=CapabilityPolicy(),
            audit_sink=DjangoAuditSink(), rate_limiter=AllowRateLimit(),
            idempotency_store=DjangoIdempotencyStore(), atomic_unit_of_work=DjangoAtomicUnitOfWork(),
        )
        self.evidence = ConfirmationEvidenceService()
        self.executor = DjangoConfirmationExecutor(evidence_service=self.evidence)
        self.actor = ActorContext(
            actor_type=ActorType.RESTAURANT_MEMBER, actor_id=str(self.owner.pk),
            permissions=frozenset({"employees.deactivate"}),
        )
        self.tenant = TenantContext(business_id=str(self.business.pk))
        self.payload = {"membership_id": self.membership.pk}
        self.locator, self.challenge = self.evidence.issue(
            capability_id="employees.deactivate", version=VERSION,
            input_digest=payload_digest(self.payload), execution_payload=self.payload,
            actor=self.actor, tenant=self.tenant,
        )
        self.evidence.approve(locator=self.locator, authenticated_actor=self.actor, tenant=self.tenant)
        self.context = ExecutionContext(
            actor=self.actor, tenant=self.tenant, channel="mcp_confirmation",
            disclosure_purpose=DISCLOSURE_PURPOSE, request_id="r1", correlation_id="c1",
            idempotency_key=self.challenge.idempotency_key,
        )

    def test_confirmation_executes_once_and_replays_committed_result(self):
        first = self.executor.execute(
            dispatcher=self.dispatcher, locator=self.locator,
            capability_id="employees.deactivate", version=VERSION,
            input_data=self.payload, context=self.context,
        )
        second_context = ExecutionContext(
            actor=self.actor, tenant=self.tenant, channel="mcp_confirmation",
            disclosure_purpose=DISCLOSURE_PURPOSE, request_id="r2", correlation_id="c2",
            idempotency_key=self.challenge.idempotency_key,
        )
        second = self.executor.execute(
            dispatcher=self.dispatcher, locator=self.locator,
            capability_id="employees.deactivate", version=VERSION,
            input_data=self.payload, context=second_context,
        )
        self.assertEqual(first.data, {"membership_id": self.membership.pk, "deactivated": True})
        self.assertEqual(second.data, first.data)
        self.membership.refresh_from_db()
        self.assertFalse(self.membership.is_active)
        self.challenge.refresh_from_db()
        self.assertEqual(self.challenge.status, ConfirmationChallenge.Status.CONSUMED)
        self.assertEqual(AuditEvent.objects.filter(outcome="success").count(), 2)

    def test_completed_result_endpoint_returns_only_exact_committed_result(self):
        from capabilities.presentation.confirmation_api import _completed_employee_deactivation_result
        self.executor.execute(
            dispatcher=self.dispatcher, locator=self.locator,
            capability_id="employees.deactivate", version=VERSION,
            input_data=self.payload, context=self.context,
        )
        self.challenge.refresh_from_db()
        self.assertEqual(
            _completed_employee_deactivation_result(
                challenge=self.challenge, actor=self.actor, tenant=self.tenant,
            ),
            {"membership_id": self.membership.pk, "deactivated": True},
        )
        self.challenge.execution_context = {"expected_membership_active": False, "expected_current_role_id": self.cashier_role.pk}
        self.assertIsNone(
            _completed_employee_deactivation_result(
                challenge=self.challenge, actor=self.actor, tenant=self.tenant,
            )
        )
