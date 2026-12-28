from django.db import transaction
from django.test import TestCase

from accounts.enums import RoleCode
from accounts.models import Business, Membership, Permission, Role, RolePermission, User
from capabilities.confirmation import ConfirmationEvidenceService
from capabilities.types import ActorContext, ActorType, CapabilityError, TenantContext, payload_digest


class EmployeeDeactivationConfirmationTests(TestCase):
    def setUp(self):
        self.business = Business.objects.create(name="Confirmation Deactivation Cafe", slug="confirmation-deactivation-cafe")
        self.owner = User.objects.create_user(email="confirm-deactivate-owner@example.test", password="test-password", name="Owner", number="confirm-deact-1")
        self.employee = User.objects.create_user(email="confirm-deactivate-employee@example.test", password="test-password", name="Ava", number="confirm-deact-2")
        self.owner_role = Role.objects.create(business=self.business, name="Owner", code=RoleCode.OWNER, is_system=True)
        self.cashier_role = Role.objects.create(business=self.business, name="Cashier", code=RoleCode.CASHIER, is_system=True)
        Membership.objects.create(user=self.owner, business=self.business, role=self.owner_role, is_active=True)
        self.membership = Membership.objects.create(user=self.employee, business=self.business, role=self.cashier_role, is_active=True)
        permission = Permission.objects.get(code="employees.deactivate")
        RolePermission.objects.get_or_create(role=self.owner_role, permission=permission)
        self.actor = ActorContext(
            actor_type=ActorType.RESTAURANT_MEMBER, actor_id=str(self.owner.pk),
            permissions=frozenset({"employees.deactivate"}),
        )
        self.tenant = TenantContext(business_id=str(self.business.pk))
        self.payload = {"membership_id": self.membership.pk}
        self.service = ConfirmationEvidenceService()

    def test_issue_binds_server_resolved_employee_and_current_role_snapshot(self):
        locator, challenge = self.service.issue(
            capability_id="employees.deactivate", version="1.0.0",
            input_digest=payload_digest(self.payload), execution_payload=self.payload,
            actor=self.actor, tenant=self.tenant,
        )
        self.assertTrue(locator)
        self.assertEqual(challenge.execution_payload, self.payload)
        self.assertEqual(challenge.execution_context, {
            "expected_membership_active": True,
            "expected_current_role_id": self.cashier_role.pk,
        })
        self.assertEqual(challenge.operation_summary, {
            "title": "Deactivate employee membership",
            "employee_name": "Ava",
            "membership_id": self.membership.pk,
            "current_role_name": "Cashier",
        })
        self.service.approve(locator=locator, authenticated_actor=self.actor, tenant=self.tenant)
        with transaction.atomic():
            evidence = self.service.consume_for_execution(
                locator=locator, actor=self.actor, tenant=self.tenant,
                capability_id="employees.deactivate", version="1.0.0",
                input_digest=challenge.input_digest, idempotency_key=challenge.idempotency_key,
            )
        self.assertTrue(evidence.expected_membership_active)
        self.assertEqual(evidence.expected_current_role_id, self.cashier_role.pk)

    def test_self_confirmation_is_rejected_and_second_owner_can_be_selected(self):
        own_membership = Membership.objects.get(user=self.owner, business=self.business)
        own_payload = {"membership_id": own_membership.pk}
        with self.assertRaises(CapabilityError):
            self.service.issue(
                capability_id="employees.deactivate", version="1.0.0",
                input_digest=payload_digest(own_payload), execution_payload=own_payload,
                actor=self.actor, tenant=self.tenant,
            )
        second = User.objects.create_user(email="confirm-deactivate-owner-two@example.test", password="test-password", name="Owner Two", number="confirm-deact-3")
        second_membership = Membership.objects.create(user=second, business=self.business, role=self.owner_role, is_active=True)
        second_payload = {"membership_id": second_membership.pk}
        _, challenge = self.service.issue(
            capability_id="employees.deactivate", version="1.0.0",
            input_digest=payload_digest(second_payload), execution_payload=second_payload,
            actor=self.actor, tenant=self.tenant,
        )
        self.assertEqual(challenge.operation_summary["current_role_name"], "Owner")

    def test_cross_business_and_inactive_memberships_cannot_be_confirmed(self):
        other = Business.objects.create(name="Other Confirmation Cafe", slug="other-confirmation-cafe")
        foreign_role = Role.objects.create(business=other, name="Cashier", code=RoleCode.CASHIER, is_system=True)
        foreign = Membership.objects.create(user=self.employee, business=other, role=foreign_role, is_active=True)
        payload = {"membership_id": foreign.pk}
        with self.assertRaises(CapabilityError):
            self.service.issue(
                capability_id="employees.deactivate", version="1.0.0",
                input_digest=payload_digest(payload), execution_payload=payload,
                actor=self.actor, tenant=self.tenant,
            )
        self.membership.is_active = False
        self.membership.save(update_fields=("is_active",))
        inactive_payload = {"membership_id": self.membership.pk}
        with self.assertRaises(CapabilityError):
            self.service.issue(
                capability_id="employees.deactivate", version="1.0.0",
                input_digest=payload_digest(inactive_payload), execution_payload=inactive_payload,
                actor=self.actor, tenant=self.tenant,
            )
