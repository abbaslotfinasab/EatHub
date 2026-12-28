from django.test import TestCase

from accounts.infrastructure.django.business_employee_read_repository import (
    DjangoBusinessEmployeeReadRepository,
)
from accounts.models import Business, Membership, Role, User


class DjangoBusinessEmployeeReadRepositoryTests(TestCase):
    def setUp(self):
        self.business = Business.objects.create(
            name="Employee Cafe", slug="employee-cafe", number="employee-1",
        )
        self.other = Business.objects.create(
            name="Other Employee Cafe", slug="other-employee-cafe", number="employee-2",
        )
        self.role = Role.objects.create(
            business=self.business, name="Cashier", code="CASHIER",
        )
        self.other_role = Role.objects.create(
            business=self.other, name="Manager", code="MANAGER",
        )

    def user(self, email, name, *, active=True):
        return User.objects.create_user(
            email=email, password="test-password", name=name,
            number=f"emp-{email.split(chr(64))[0][:16]}", is_active=active,
        )

    def test_lists_only_active_members_for_selected_active_business(self):
        active = self.user("active@example.com", "Alice")
        inactive_user = self.user("inactive@example.com", "Inactive", active=False)
        foreign = self.user("foreign@example.com", "Foreign")
        Membership.objects.create(user=active, business=self.business, role=self.role, is_active=True)
        Membership.objects.create(user=inactive_user, business=self.business, role=self.role, is_active=True)
        Membership.objects.create(user=foreign, business=self.other, role=self.other_role, is_active=True)
        inactive_member = self.user("inactive-member@example.com", "Inactive Member")
        Membership.objects.create(
            user=inactive_member, business=self.business, role=self.role, is_active=False,
        )

        rows = DjangoBusinessEmployeeReadRepository().list_active_business_employees(
            business_id=self.business.pk, limit=100, offset=0,
        )
        self.assertEqual(
            [(row.display_name, row.role_name, row.role_code) for row in rows],
            [("Alice", "Cashier", "CASHIER")],
        )
        self.assertEqual(len(rows), 1)
        self.assertTrue(rows[0].membership_id)

    def test_inactive_business_is_excluded(self):
        inactive_business = Business.objects.create(
            name="Inactive Employee Cafe", slug="inactive-employee-cafe",
            number="employee-3", is_active=False,
        )
        inactive_role = Role.objects.create(
            business=inactive_business, name="Cashier", code="CASHIER",
        )
        user = self.user("inactive-business@example.com", "Inactive Business")
        Membership.objects.create(
            user=user, business=inactive_business, role=inactive_role, is_active=True,
        )
        rows = DjangoBusinessEmployeeReadRepository().list_active_business_employees(
            business_id=inactive_business.pk, limit=100, offset=0,
        )
        self.assertEqual(rows, ())

    def test_deterministic_pagination(self):
        for index in range(5):
            user = self.user(f"page{index}@example.com", f"Employee {index}")
            Membership.objects.create(user=user, business=self.business, role=self.role, is_active=True)
        rows = DjangoBusinessEmployeeReadRepository().list_active_business_employees(
            business_id=self.business.pk, limit=2, offset=2,
        )
        self.assertEqual([row.display_name for row in rows], ["Employee 2", "Employee 3"])

    def test_invalid_bounds_are_rejected(self):
        for limit, offset in ((0, 0), (1, -1), (True, 0)):
            with self.subTest(limit=limit, offset=offset), self.assertRaises(ValueError):
                DjangoBusinessEmployeeReadRepository().list_active_business_employees(
                    business_id=self.business.pk, limit=limit, offset=offset,
                )
