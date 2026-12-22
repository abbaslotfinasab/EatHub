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
