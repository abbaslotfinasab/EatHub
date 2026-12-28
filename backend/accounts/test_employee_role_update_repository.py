from django.test import TestCase

from accounts.application.employee_role_update import EmployeeRoleUpdateDenied, EmployeeRoleUpdateUnavailable
from accounts.infrastructure.django.employee_role_update_repository import DjangoEmployeeRoleUpdateRepository
from accounts.models import Business, Membership, Permission, Role, RolePermission, User


class EmployeeRoleUpdateRepositoryTests(TestCase):
    def setUp(self):
        self.business = Business.objects.create(name="Role Change Cafe", slug="role-change-cafe")
        self.other = Business.objects.create(name="Other Role Cafe", slug="other-role-cafe")
        self.owner = User.objects.create_user(email="role-owner@example.test", password="test-password", name="Owner", number="role-owner-1")
        self.employee = User.objects.create_user(email="role-employee@example.test", password="test-password", name="Employee", number="role-employee-1")
        self.other_employee = User.objects.create_user(email="role-other@example.test", password="test-password", name="Other", number="role-other-1")
        self.owner_role = Role.objects.create(business=self.business, name="Owner", code="OWNER", is_system=True)
        self.cashier = Role.objects.create(business=self.business, name="Cashier", code="CASHIER", is_system=True)
        self.manager = Role.objects.create(business=self.business, name="Manager", code="MANAGER", is_system=True)
        self.foreign_role = Role.objects.create(business=self.other, name="Manager", code="MANAGER", is_system=True)
        self.owner_membership = Membership.objects.create(user=self.owner, business=self.business, role=self.owner_role, is_active=True)
        self.employee_membership = Membership.objects.create(user=self.employee, business=self.business, role=self.cashier, is_active=True)
        self.foreign_membership = Membership.objects.create(user=self.other_employee, business=self.other, role=self.foreign_role, is_active=True)
        permission = Permission.objects.create(code="employees.update", name="Update Employee Roles")
        RolePermission.objects.create(role=self.owner_role, permission=permission)
        self.repository = DjangoEmployeeRoleUpdateRepository()

    def test_owner_can_change_active_employee_role_within_business(self):
        self.repository.update_employee_role(actor_id=self.owner.pk, business_id=self.business.pk, membership_id=self.employee_membership.pk, role_id=self.manager.pk)
        self.employee_membership.refresh_from_db()
        self.assertEqual(self.employee_membership.role_id, self.manager.pk)

    def test_non_owner_is_denied_even_if_membership_is_active(self):
        with self.assertRaises(EmployeeRoleUpdateDenied):
            self.repository.update_employee_role(actor_id=self.employee.pk, business_id=self.business.pk, membership_id=self.owner_membership.pk, role_id=self.manager.pk)

    def test_missing_live_permission_is_denied(self):
        RolePermission.objects.filter(role=self.owner_role, permission__code="employees.update").delete()
        with self.assertRaises(EmployeeRoleUpdateDenied):
            self.repository.update_employee_role(actor_id=self.owner.pk, business_id=self.business.pk, membership_id=self.employee_membership.pk, role_id=self.manager.pk)

    def test_owner_target_and_owner_assignment_are_rejected(self):
        with self.assertRaises(EmployeeRoleUpdateDenied):
            self.repository.update_employee_role(actor_id=self.owner.pk, business_id=self.business.pk, membership_id=self.owner_membership.pk, role_id=self.manager.pk)
        with self.assertRaises(EmployeeRoleUpdateUnavailable):
            self.repository.update_employee_role(actor_id=self.owner.pk, business_id=self.business.pk, membership_id=self.employee_membership.pk, role_id=self.owner_role.pk)

    def test_cross_business_target_and_role_are_rejected(self):
        with self.assertRaises(EmployeeRoleUpdateUnavailable):
            self.repository.update_employee_role(actor_id=self.owner.pk, business_id=self.business.pk, membership_id=self.foreign_membership.pk, role_id=self.manager.pk)
        with self.assertRaises(EmployeeRoleUpdateUnavailable):
            self.repository.update_employee_role(actor_id=self.owner.pk, business_id=self.business.pk, membership_id=self.employee_membership.pk, role_id=self.foreign_role.pk)

    def test_inactive_user_and_business_are_rejected(self):
        self.employee.is_active = False
        self.employee.save(update_fields=["is_active"])
        with self.assertRaises(EmployeeRoleUpdateUnavailable):
            self.repository.update_employee_role(actor_id=self.owner.pk, business_id=self.business.pk, membership_id=self.employee_membership.pk, role_id=self.manager.pk)
