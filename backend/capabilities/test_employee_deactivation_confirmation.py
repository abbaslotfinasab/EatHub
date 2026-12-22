from django.db import transaction
from django.test import SimpleTestCase, TestCase

from accounts.models import Business, Membership, Role, User
from capabilities.confirmation import (
    ConfirmationEvidenceService, _canonical_execution_payload, _operation_summary,
)
from capabilities.types import ActorContext, ActorType, CapabilityError, TenantContext, payload_digest


class EmployeeDeactivationConfirmationContractTests(SimpleTestCase):
    def test_payload_is_exact_and_strictly_integer_typed(self):
        self.assertEqual(
            _canonical_execution_payload(
                capability_id="employees.deactivate", version="1.0.0",
                payload={"membership_id": 81},
            ),
            {"membership_id": 81},
        )
        for payload in (
            {"membership_id": True},
            {"membership_id": 0},
            {"membership_id": 81, "business_id": 73},
        ):
            with self.subTest(payload=payload), self.assertRaises(CapabilityError):
                _canonical_execution_payload(
                    capability_id="employees.deactivate", version="1.0.0", payload=payload,
                )

    def test_summary_uses_server_resolved_employee_and_role(self):
        self.assertEqual(
            _operation_summary(
                "employees.deactivate", {"membership_id": 81},
                display_context={"employee_name": "Ava", "current_role_name": "Cashier"},
            ),
            {
                "title": "Deactivate employee membership",
                "employee_name": "Ava",
                "membership_id": 81,
                "current_role_name": "Cashier",
            },
        )


class EmployeeDeactivationConfirmationDisplayTests(TestCase):
    def setUp(self):
        self.business = Business.objects.create(name="Deactivate Display", slug="deactivate-display")
        self.owner = User.objects.create_user(
            email="deactivate-owner@example.test", password="test-password",
            name="Owner", number="994001",
        )
        self.employee = User.objects.create_user(
            email="deactivate-employee@example.test", password="test-password",
            name="Ava", number="994002",
        )
        self.owner_role = Role.objects.create(
            business=self.business, name="Owner", code="OWNER", is_system=True,
        )
        self.employee_role = Role.objects.create(
            business=self.business, name="Cashier", code="CASHIER", is_system=True,
        )
        Membership.objects.create(
            user=self.owner, business=self.business, role=self.owner_role, is_active=True,
        )
        self.membership = Membership.objects.create(
            user=self.employee, business=self.business, role=self.employee_role, is_active=True,
        )

    def test_issue_binds_active_state_and_server_display_labels(self):
        actor = ActorContext(actor_type=ActorType.RESTAURANT_MEMBER, actor_id=str(self.owner.pk))
        tenant = TenantContext(business_id=str(self.business.pk))
        payload = {"membership_id": self.membership.pk}
        _, challenge = ConfirmationEvidenceService().issue(
            capability_id="employees.deactivate",
            version="1.0.0",
            input_digest=payload_digest(payload),
            execution_payload=payload,
            actor=actor,
            tenant=tenant,
        )
        self.assertEqual(challenge.execution_payload, {
            **payload, "_expected_membership_active": True,
            "_expected_current_role_id": self.employee_role.pk,
        })
        self.assertEqual(challenge.operation_summary, {
            "title": "Deactivate employee membership",
            "employee_name": "Ava",
            "membership_id": self.membership.pk,
            "current_role_name": "Cashier",
        })
        evidence_service = ConfirmationEvidenceService()
        evidence_service.approve(locator=_, authenticated_actor=actor, tenant=tenant)
        with transaction.atomic():
            evidence = evidence_service.consume_for_execution(
                locator=_,
                actor=actor,
                tenant=tenant,
                capability_id="employees.deactivate",
                version="1.0.0",
                input_digest=challenge.input_digest,
                idempotency_key=challenge.idempotency_key,
            )
        self.assertTrue(evidence.expected_membership_active)
        self.assertEqual(evidence.expected_current_role_id, self.employee_role.pk)

    def test_issue_rejects_self_deactivation_and_cross_tenant_target(self):
        actor = ActorContext(actor_type=ActorType.RESTAURANT_MEMBER, actor_id=str(self.owner.pk))
        tenant = TenantContext(business_id=str(self.business.pk))
        with self.assertRaises(CapabilityError):
            ConfirmationEvidenceService().issue(
                capability_id="employees.deactivate", version="1.0.0",
                input_digest=payload_digest({"membership_id": Membership.objects.get(user=self.owner,business=self.business).pk}),
                execution_payload={"membership_id": Membership.objects.get(user=self.owner,business=self.business).pk},
                actor=actor, tenant=tenant,
            )
        other = Business.objects.create(name="Other Deactivate", slug="other-deactivate")
        other_role = Role.objects.create(business=other, name="Cashier", code="CASHIER")
        foreign = Membership.objects.create(
            user=self.employee, business=other, role=other_role, is_active=True,
        )
        with self.assertRaises(CapabilityError):
            ConfirmationEvidenceService().issue(
                capability_id="employees.deactivate", version="1.0.0",
                input_digest=payload_digest({"membership_id": foreign.pk}),
                execution_payload={"membership_id": foreign.pk},
                actor=actor, tenant=tenant,
            )
