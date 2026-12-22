from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from unittest import skipUnless

from django.db import close_old_connections, connection
from django.test import TestCase, TransactionTestCase

from accounts.application.deactivate_employee import (
    DeactivateEmployee, EmployeeDeactivationConflict, EmployeeDeactivationDenied,
    EmployeeDeactivationUnavailable,
)
from accounts.enums import RoleCode
from accounts.models import Business, Membership, Permission, Role, RolePermission, User
from core.enums import PermissionCode


class DeactivateEmployeeTests(TestCase):
    def setUp(self):
        self.owner = User.objects.create_user(
            email="deactivate-owner@example.test", password="test-password",
            name="Owner", number="995001",
        )
        self.employee = User.objects.create_user(
            email="deactivate-employee@example.test", password="test-password",
            name="Employee", number="995002",
        )
        self.business = Business.objects.create(name="Deactivate Test", slug="deactivate-test")
        self.owner_role = Role.objects.create(
            business=self.business, name="Owner", code=RoleCode.OWNER, is_system=True,
        )
        self.cashier_role = Role.objects.create(
            business=self.business, name="Cashier", code=RoleCode.CASHIER, is_system=True,
        )
        self.owner_membership = Membership.objects.create(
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
        self.service = DeactivateEmployee()

    def deactivate(self, *, actor=None, target=None, expected_active=True):
        return self.service.execute(
            actor_id=(actor or self.owner).pk,
            business_id=self.business.pk,
            membership_id=(target or self.employee_membership).pk,
            expected_active=expected_active,
            expected_current_role_id=(target or self.employee_membership).role_id,
        )

    def test_owner_can_deactivate_active_employee_membership(self):
        self.assertEqual(self.deactivate(), self.employee_membership.pk)
        self.employee_membership.refresh_from_db()
        self.assertFalse(self.employee_membership.is_active)

    def test_non_owner_is_denied_even_if_granted_manage_permission(self):
        manager = User.objects.create_user(
            email="deactivate-manager@example.test", password="test-password",
            name="Manager", number="995003",
        )
        manager_membership = Membership.objects.create(
            user=manager, business=self.business, role=self.cashier_role, is_active=True,
        )
        permission = Permission.objects.get(code=PermissionCode.EMPLOYEES_MANAGE)
        RolePermission.objects.get_or_create(role=self.cashier_role, permission=permission)
        with self.assertRaises(EmployeeDeactivationDenied):
            self.deactivate(actor=manager)
        manager_membership.refresh_from_db()
        self.assertTrue(manager_membership.is_active)

    def test_missing_owner_permission_is_denied(self):
        RolePermission.objects.filter(role=self.owner_role).delete()
        with self.assertRaises(EmployeeDeactivationDenied):
            self.deactivate()

    def test_custom_role_with_owner_code_is_not_authoritative(self):
        self.owner_role.is_system = False
        self.owner_role.save(update_fields=("is_system",))
        with self.assertRaises(EmployeeDeactivationDenied):
            self.deactivate()
        self.employee_membership.refresh_from_db()
        self.assertTrue(self.employee_membership.is_active)

    def test_target_membership_with_foreign_current_role_is_unavailable(self):
        other = Business.objects.create(name="Foreign Role Business", slug="foreign-role-business")
        foreign_role = Role.objects.create(
            business=other, name="Foreign Cashier", code=RoleCode.CASHIER, is_system=True,
        )
        self.employee_membership.role = foreign_role
        self.employee_membership.save(update_fields=("role",))
        with self.assertRaises(EmployeeDeactivationUnavailable):
            self.deactivate()

    def test_owner_cannot_deactivate_themselves(self):
        with self.assertRaises(EmployeeDeactivationDenied):
            self.deactivate(target=self.owner_membership)
        self.owner_membership.refresh_from_db()
        self.assertTrue(self.owner_membership.is_active)

    def test_an_owner_can_deactivate_another_owner_when_one_remains(self):
        second = User.objects.create_user(
            email="deactivate-owner-two@example.test", password="test-password",
            name="Owner Two", number="995004",
        )
        second_membership = Membership.objects.create(
            user=second, business=self.business, role=self.owner_role, is_active=True,
        )
        self.assertEqual(self.deactivate(target=second_membership), second_membership.pk)
        second_membership.refresh_from_db()
        self.assertFalse(second_membership.is_active)

    def test_role_changed_after_confirmation_is_rejected(self):
        manager_role = Role.objects.create(
            business=self.business, name="Manager", code=RoleCode.MANAGER, is_system=True,
        )
        expected_role_id = self.employee_membership.role_id
        self.employee_membership.role = manager_role
        self.employee_membership.save(update_fields=("role",))
        with self.assertRaises(EmployeeDeactivationConflict):
            self.service.execute(
                actor_id=self.owner.pk,
                business_id=self.business.pk,
                membership_id=self.employee_membership.pk,
                expected_active=True,
                expected_current_role_id=expected_role_id,
            )
        self.employee_membership.refresh_from_db()
        self.assertTrue(self.employee_membership.is_active)
        self.assertEqual(self.employee_membership.role_id, manager_role.pk)

    def test_inactive_employee_is_unavailable(self):
        self.employee_membership.is_active = False
        self.employee_membership.save(update_fields=("is_active",))
        with self.assertRaises(EmployeeDeactivationUnavailable):
            self.deactivate()

    def test_stale_confirmation_fails_closed(self):
        self.employee_membership.is_active = False
        self.employee_membership.save(update_fields=("is_active",))
        with self.assertRaises(EmployeeDeactivationUnavailable):
            self.deactivate(expected_active=True)


@skipUnless(connection.vendor == "postgresql", "PostgreSQL row-locking semantics are required")
class ConcurrentEmployeeDeactivationTests(TransactionTestCase):
    reset_sequences = True

    def setUp(self):
        self.owner_a = User.objects.create_user(
            email="deactivate-concurrent-a@example.test", password="test-password",
            name="Owner A", number="996001",
        )
        self.owner_b = User.objects.create_user(
            email="deactivate-concurrent-b@example.test", password="test-password",
            name="Owner B", number="996002",
        )
        self.business = Business.objects.create(name="Concurrent Deactivate", slug="concurrent-deactivate")
        self.owner_role = Role.objects.create(
            business=self.business, name="Owner", code=RoleCode.OWNER, is_system=True,
        )
        self.membership_a = Membership.objects.create(
            user=self.owner_a, business=self.business, role=self.owner_role, is_active=True,
        )
        self.membership_b = Membership.objects.create(
            user=self.owner_b, business=self.business, role=self.owner_role, is_active=True,
        )
        permission, _ = Permission.objects.get_or_create(
            code=PermissionCode.EMPLOYEES_MANAGE,
            defaults={"name": "Manage Employee Roles"},
        )
        RolePermission.objects.get_or_create(role=self.owner_role, permission=permission)

    def test_concurrent_mutual_owner_deactivation_never_removes_both_owners(self):
        barrier = Barrier(2)

        def attempt(actor_id, target_id):
            close_old_connections()
            try:
                barrier.wait(timeout=10)
                DeactivateEmployee().execute(
                    actor_id=actor_id,
                    business_id=self.business.pk,
                    membership_id=target_id,
                    expected_active=True,
                    expected_current_role_id=self.owner_role.pk,
                )
                return "success"
            except (EmployeeDeactivationDenied, EmployeeDeactivationConflict, EmployeeDeactivationUnavailable):
                return "denied"
            finally:
                close_old_connections()

        with ThreadPoolExecutor(max_workers=2) as pool:
            outcomes = list(pool.map(
                lambda pair: attempt(*pair),
                ((self.owner_a.pk, self.membership_b.pk), (self.owner_b.pk, self.membership_a.pk)),
            ))
        self.assertCountEqual(outcomes, ["success", "denied"])
        self.assertEqual(Membership.objects.filter(
            business=self.business, is_active=True, role__code=RoleCode.OWNER,
        ).count(), 1)
