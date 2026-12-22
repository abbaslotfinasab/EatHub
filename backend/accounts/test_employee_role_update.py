from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from unittest import skipUnless

from django.db import close_old_connections, connection
from django.test import TestCase, TransactionTestCase

from accounts.application.update_employee_role import (
    EmployeeRoleChangeConflict,
    EmployeeRoleChangeDenied,
    EmployeeRoleChangeUnavailable,
    UpdateEmployeeRole,
)
from accounts.enums import RoleCode
from accounts.models import Business, Membership, Permission, Role, RolePermission, User
from core.enums import PermissionCode


class UpdateEmployeeRoleTests(TestCase):
    def setUp(self):
        self.owner = User.objects.create_user(
            email="role-owner@example.test", password="test-password",
            name="Owner", number="991001",
        )
        self.employee = User.objects.create_user(
            email="role-employee@example.test", password="test-password",
            name="Employee", number="991002",
        )
        self.business = Business.objects.create(name="Role Test", slug="role-test")
        self.owner_role = Role.objects.create(
            business=self.business, name="Owner", code=RoleCode.OWNER, is_system=True,
        )
        self.cashier_role = Role.objects.create(
            business=self.business, name="Cashier", code=RoleCode.CASHIER, is_system=True,
        )
        self.manager_role = Role.objects.create(
            business=self.business, name="Manager", code=RoleCode.MANAGER, is_system=True,
        )
        self.owner_membership = Membership.objects.create(
            user=self.owner, business=self.business, role=self.owner_role, is_active=True,
        )
        self.employee_membership = Membership.objects.create(
            user=self.employee, business=self.business, role=self.cashier_role, is_active=True,
        )
        self.permission, _ = Permission.objects.get_or_create(
            code=PermissionCode.EMPLOYEES_MANAGE,
            defaults={"name": "Manage Employee Roles"},
        )
        RolePermission.objects.get_or_create(role=self.owner_role, permission=self.permission)
        self.service = UpdateEmployeeRole()

    def change(self, *, actor=None, target=None, role=None, expected_current_role_id=None):
        target_membership = target or self.employee_membership
        return self.service.execute(
            actor_id=(actor or self.owner).pk,
            business_id=self.business.pk,
            membership_id=target_membership.pk,
            role_id=(role or self.manager_role).pk,
            expected_current_role_id=(
                target_membership.role_id
                if expected_current_role_id is None
                else expected_current_role_id
            ),
        )

    def test_owner_can_change_active_employee_role(self):
        returned_id = self.change()
        self.employee_membership.refresh_from_db()
        self.assertEqual(returned_id, self.employee_membership.pk)
        self.assertEqual(self.employee_membership.role_id, self.manager_role.pk)

    def test_non_owner_is_denied_even_if_role_has_permission(self):
        manager = User.objects.create_user(
            email="role-manager@example.test", password="test-password",
            name="Manager", number="991003",
        )
        manager_membership = Membership.objects.create(
            user=manager, business=self.business, role=self.manager_role, is_active=True,
        )
        RolePermission.objects.create(role=self.manager_role, permission=self.permission)
        with self.assertRaises(EmployeeRoleChangeDenied):
            self.change(actor=manager)
        manager_membership.refresh_from_db()
        self.assertEqual(manager_membership.role_id, self.manager_role.pk)

    def test_missing_owner_permission_is_denied(self):
        RolePermission.objects.filter(role=self.owner_role, permission=self.permission).delete()
        with self.assertRaises(EmployeeRoleChangeDenied):
            self.change()

    def test_owner_role_cannot_be_assigned_through_employee_change(self):
        with self.assertRaises(EmployeeRoleChangeUnavailable):
            self.change(role=self.owner_role)
        self.employee_membership.refresh_from_db()
        self.assertEqual(self.employee_membership.role_id, self.cashier_role.pk)

    def test_last_active_owner_cannot_be_demoted(self):
        with self.assertRaises(EmployeeRoleChangeConflict):
            self.change(target=self.owner_membership)
        self.owner_membership.refresh_from_db()
        self.assertEqual(self.owner_membership.role_id, self.owner_role.pk)

    def test_owner_can_be_demoted_only_when_another_active_owner_remains(self):
        second_owner = User.objects.create_user(
            email="role-owner-two@example.test", password="test-password",
            name="Owner Two", number="991004",
        )
        Membership.objects.create(
            user=second_owner, business=self.business, role=self.owner_role, is_active=True,
        )
        self.change(target=self.owner_membership)
        self.owner_membership.refresh_from_db()
        self.assertEqual(self.owner_membership.role_id, self.manager_role.pk)

    def test_inactive_employee_is_unavailable(self):
        self.employee_membership.is_active = False
        self.employee_membership.save(update_fields=("is_active",))
        with self.assertRaises(EmployeeRoleChangeUnavailable):
            self.change()

    def test_role_from_another_business_is_unavailable(self):
        other = Business.objects.create(name="Other Role Test", slug="other-role-test")
        foreign_role = Role.objects.create(
            business=other, name="Foreign Cashier", code=RoleCode.CASHIER, is_system=True,
        )
        with self.assertRaises(EmployeeRoleChangeUnavailable):
            self.change(role=foreign_role)

    def test_role_changed_after_confirmation_is_rejected(self):
        confirmed_role_id = self.employee_membership.role_id
        self.employee_membership.role = self.manager_role
        self.employee_membership.save(update_fields=("role",))
        with self.assertRaises(EmployeeRoleChangeConflict):
            self.change(
                role=self.cashier_role,
                expected_current_role_id=confirmed_role_id,
            )
        self.employee_membership.refresh_from_db()
        self.assertEqual(self.employee_membership.role_id, self.manager_role.pk)

    def test_same_role_is_a_conflict(self):
        with self.assertRaises(EmployeeRoleChangeConflict):
            self.change(role=self.cashier_role)


@skipUnless(connection.vendor == "postgresql", "PostgreSQL row-locking semantics are required")
class ConcurrentEmployeeRoleConfirmationTests(TransactionTestCase):
    reset_sequences = True

    def setUp(self):
        self.owner = User.objects.create_user(
            email="concurrent-owner@example.test", password="test-password",
            name="Owner", number="993001",
        )
        self.employee = User.objects.create_user(
            email="concurrent-employee@example.test", password="test-password",
            name="Employee", number="993002",
        )
        self.business = Business.objects.create(name="Concurrent Role Test", slug="concurrent-role-test")
        self.owner_role = Role.objects.create(
            business=self.business, name="Owner", code=RoleCode.OWNER, is_system=True,
        )
        self.cashier_role = Role.objects.create(
            business=self.business, name="Cashier", code=RoleCode.CASHIER, is_system=True,
        )
        self.manager_role = Role.objects.create(
            business=self.business, name="Manager", code=RoleCode.MANAGER, is_system=True,
        )
        self.supervisor_role = Role.objects.create(
            business=self.business, name="Supervisor", code="SUPERVISOR", is_system=False,
        )
        Membership.objects.create(
            user=self.owner, business=self.business, role=self.owner_role, is_active=True,
        )
        self.employee_membership = Membership.objects.create(
            user=self.employee, business=self.business, role=self.cashier_role, is_active=True,
        )
        permission, _ = Permission.objects.get_or_create(
            code=PermissionCode.EMPLOYEES_MANAGE,
            defaults={"name": "Manage Employee Roles"},
        )
        RolePermission.objects.get_or_create(role=self.owner_role, permission=permission)

    def test_only_one_of_two_concurrent_confirmations_for_same_old_role_can_execute(self):
        barrier = Barrier(2)
        expected_role_id = self.cashier_role.pk

        def attempt(role_id):
            close_old_connections()
            try:
                barrier.wait(timeout=10)
                UpdateEmployeeRole().execute(
                    actor_id=self.owner.pk,
                    business_id=self.business.pk,
                    membership_id=self.employee_membership.pk,
                    role_id=role_id,
                    expected_current_role_id=expected_role_id,
                )
                return "success"
            except EmployeeRoleChangeConflict:
                return "stale"
            finally:
                close_old_connections()

        with ThreadPoolExecutor(max_workers=2) as pool:
            outcomes = list(pool.map(attempt, (self.manager_role.pk, self.supervisor_role.pk)))

        self.assertCountEqual(outcomes, ["success", "stale"])
        self.employee_membership.refresh_from_db()
        self.assertIn(self.employee_membership.role_id, (self.manager_role.pk, self.supervisor_role.pk))
