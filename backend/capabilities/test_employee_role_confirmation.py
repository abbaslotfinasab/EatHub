from django.test import SimpleTestCase

from capabilities.confirmation import _canonical_execution_payload, _operation_summary
from capabilities.types import CapabilityError


class EmployeeRoleConfirmationContractTests(SimpleTestCase):
    def test_role_payload_is_exact_and_strictly_integer_typed(self):
        payload = {"membership_id": 81, "role_id": 9}
        self.assertEqual(
            _canonical_execution_payload(
                capability_id="employees.update_role",
                version="1.0.0",
                payload=payload,
            ),
            payload,
        )
        for invalid in (
            {"membership_id": 81, "role_id": 9, "business_id": 73},
            {"membership_id": True, "role_id": 9},
            {"membership_id": 81, "role_id": "9"},
            {"membership_id": 0, "role_id": 9},
        ):
            with self.subTest(payload=invalid), self.assertRaises(CapabilityError):
                _canonical_execution_payload(
                    capability_id="employees.update_role",
                    version="1.0.0",
                    payload=invalid,
                )

    def test_summary_is_generated_from_canonical_allowlisted_payload(self):
        summary = _operation_summary(
            "employees.update_role",
            {"membership_id": 81, "role_id": 9},
        )
        self.assertEqual(summary, {
            "title": "Change employee role",
            "employee_name": "Employee",
            "membership_id": 81,
            "current_role_name": "Current role",
            "target_role_name": "Selected role",
            "target_role_id": 9,
        })

    def test_summary_uses_only_server_resolved_display_context(self):
        summary = _operation_summary(
            "employees.update_role",
            {"membership_id": 81, "role_id": 9},
            display_context={
                "employee_name": "Ava",
                "current_role_name": "Cashier",
                "target_role_name": "Manager",
            },
        )
        self.assertEqual(summary["employee_name"], "Ava")
        self.assertEqual(summary["current_role_name"], "Cashier")
        self.assertEqual(summary["target_role_name"], "Manager")
        self.assertEqual(summary["membership_id"], 81)
        self.assertEqual(summary["target_role_id"], 9)


from accounts.models import Business, Membership, Role, User
from capabilities.confirmation import ConfirmationEvidenceService
from capabilities.types import ActorContext, ActorType, TenantContext, payload_digest
from django.test import TestCase


class EmployeeRoleConfirmationDisplayTests(TestCase):
    def setUp(self):
        self.business = Business.objects.create(name="Display Test", slug="display-test")
        self.employee = User.objects.create_user(
            email="display-employee@example.test",
            password="test-password",
            name="Ava",
            number="992001",
        )
        self.current_role = Role.objects.create(
            business=self.business, name="Cashier", code="CASHIER", is_system=True,
        )
        self.target_role = Role.objects.create(
            business=self.business, name="Manager", code="MANAGER", is_system=True,
        )
        self.membership = Membership.objects.create(
            user=self.employee,
            business=self.business,
            role=self.current_role,
            is_active=True,
        )
        self.actor = ActorContext(
            actor_type=ActorType.RESTAURANT_MEMBER,
            actor_id="992999",
        )
        self.tenant = TenantContext(business_id=str(self.business.pk))

    def test_issue_resolves_employee_and_role_labels_from_selected_tenant(self):
        payload = {
            "membership_id": self.membership.pk,
            "role_id": self.target_role.pk,
        }
        _, challenge = ConfirmationEvidenceService().issue(
            capability_id="employees.update_role",
            version="1.0.0",
            input_digest=payload_digest(payload),
            execution_payload=payload,
            actor=self.actor,
            tenant=self.tenant,
        )
        self.assertEqual(challenge.execution_payload, {
            **payload,
            "_expected_current_role_id": self.current_role.pk,
        })
        self.assertEqual(challenge.operation_summary, {
            "title": "Change employee role",
            "employee_name": "Ava",
            "membership_id": self.membership.pk,
            "current_role_name": "Cashier",
            "target_role_name": "Manager",
            "target_role_id": self.target_role.pk,
        })

    def test_issue_rejects_membership_from_another_tenant(self):
        other_business = Business.objects.create(
            name="Other Business", slug="other-business",
        )
        other_role = Role.objects.create(
            business=other_business, name="Cashier", code="CASHIER", is_system=True,
        )
        other_member = Membership.objects.create(
            user=self.employee,
            business=other_business,
            role=other_role,
            is_active=True,
        )
        payload = {
            "membership_id": other_member.pk,
            "role_id": self.target_role.pk,
        }
        from capabilities.types import CapabilityError
        with self.assertRaises(CapabilityError):
            ConfirmationEvidenceService().issue(
                capability_id="employees.update_role",
                version="1.0.0",
                input_digest=payload_digest(payload),
                execution_payload=payload,
                actor=self.actor,
                tenant=self.tenant,
            )
