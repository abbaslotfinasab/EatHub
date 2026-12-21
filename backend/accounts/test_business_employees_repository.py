from django.test import TestCase

from accounts.models import Business, Membership, Role, User
from accounts.infrastructure.django.business_employee_read_repository import (
    DjangoBusinessEmployeeReadRepository,
)


class DjangoBusinessEmployeeReadRepositoryTests(TestCase):
    def setUp(self):
        self.business = Business.objects.create(
            name="Employees Cafe", slug="employees-cafe", number="employees-1"
        )
        self.other_business = Business.objects.create(
            name="Other Cafe", slug="employees-other", number="employees-2"
        )
        self.role = Role.objects.create(
            business=self.business, name="Cashier", code="CASHIER"
        )
        self.other_role = Role.objects.create(
            business=self.other_business, name="Manager", code="MANAGER"
        )

    def _user(self, email, name):
        return User.objects.create_user(
            email=email,
            password="test-password",
            name=name,
            number=f"employee-test-{email.split('@')[0]}",
        )

    def test_lists_only_active_members_for_selected_active_business(self):
        user = self._user("sam@example.test", "Sam")
        other_user = self._user("other@example.test", "Other")
        Membership.objects.create(user=user, business=self.business, role=self.role, is_active=True)
        Membership.objects.create(user=other_user, business=self.other_business, role=self.other_role, is_active=True)

        rows = DjangoBusinessEmployeeReadRepository().list_business_employees(
            business_id=self.business.pk, limit=10, offset=0
        )
        self.assertEqual(
            [(row.display_name, row.role_code) for row in rows],
            [("Sam", "CASHIER")],
        )

    def test_excludes_inactive_memberships_and_inactive_users(self):
        inactive = self._user("inactive@example.test", "Inactive")
        Membership.objects.create(user=inactive, business=self.business, role=self.role, is_active=False)
        disabled = self._user("disabled@example.test", "Disabled")
        disabled.is_active = False
        disabled.save(update_fields=("is_active",))
        Membership.objects.create(user=disabled, business=self.business, role=self.role, is_active=True)

        rows = DjangoBusinessEmployeeReadRepository().list_business_employees(
            business_id=self.business.pk, limit=10, offset=0
        )
        self.assertEqual(rows, ())

    def test_repository_paginates_deterministically(self):
        for name in ("Zoe", "Amy", "Mia"):
            user = self._user(f"{name.lower()}@example.test", name)
            Membership.objects.create(user=user, business=self.business, role=self.role, is_active=True)
        rows = DjangoBusinessEmployeeReadRepository().list_business_employees(
            business_id=self.business.pk, limit=2, offset=1
        )
        self.assertEqual([row.display_name for row in rows], ["Mia", "Zoe"])
