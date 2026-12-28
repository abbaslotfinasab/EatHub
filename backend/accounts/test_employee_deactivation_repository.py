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
from accounts.infrastructure.django.employee_deactivation_repository import DjangoEmployeeDeactivationRepository
from accounts.models import Business, Membership, Permission, Role, RolePermission, User


class EmployeeDeactivationRepositoryTests(TestCase):
    def setUp(self):
        self.business = Business.objects.create(name="Deactivate Cafe", slug="deactivate-cafe")
        self.other_business = Business.objects.create(name="Other Cafe", slug="other-deactivate-cafe")
        self.owner = User.objects.create_user(email="deactivate-owner@example.test", password="test-password", name="Owner", number="deact-1")
        self.employee = User.objects.create_user(email="deactivate-employee@example.test", password="test-password", name="Ava", number="deact-2")
        self.owner_role = Role.objects.create(business=self.business, name="Owner", code=RoleCode.OWNER, is_system=True)
        self.cashier_role = Role.objects.create(business=self.business, name="Cashier", code=RoleCode.CASHIER, is_system=True)
        self.foreign_role = Role.objects.create(business=self.other_business, name="Cashier", code=RoleCode.CASHIER, is_system=True)
        self.owner_membership = Membership.objects.create(user=self.owner, business=self.business, role=self.owner_role, is_active=True)
        self.employee_membership = Membership.objects.create(user=self.employee, business=self.business, role=self.cashier_role, is_active=True)
        permission = Permission.objects.get(code="employees.deactivate")
        RolePermission.objects.get_or_create(role=self.owner_role, permission=permission)
        self.repository = DjangoEmployeeDeactivationRepository()

    def deactivate(self, *, actor=None, target=None, expected_role_id=None):
        target = target or self.employee_membership
        return self.repository.deactivate_employee(
            actor_id=(actor or self.owner).pk, business_id=self.business.pk,
            membership_id=target.pk,
            expected_current_role_id=expected_role_id or target.role_id,
        )

    def test_owner_can_deactivate_employee_membership_without_deleting_it(self):
        result = self.deactivate()
        self.assertEqual(result, self.employee_membership.pk)
        self.employee_membership.refresh_from_db()
        self.assertFalse(self.employee_membership.is_active)
        self.assertTrue(Membership.objects.filter(pk=self.employee_membership.pk).exists())

    def test_non_owner_is_denied_even_if_granted_deactivation_permission(self):
        manager = User.objects.create_user(email="deactivate-manager@example.test", password="test-password", name="Manager", number="deact-3")
        manager_role = Role.objects.create(business=self.business, name="Manager", code=RoleCode.MANAGER, is_system=True)
        manager_membership = Membership.objects.create(user=manager, business=self.business, role=manager_role, is_active=True)
        permission = Permission.objects.get(code="employees.deactivate")
        RolePermission.objects.get_or_create(role=manager_role, permission=permission)
        with self.assertRaises(EmployeeDeactivationDenied):
            self.deactivate(actor=manager, target=self.employee_membership)
        manager_membership.refresh_from_db()
        self.assertTrue(manager_membership.is_active)

    def test_missing_live_owner_permission_is_denied(self):
        RolePermission.objects.filter(role=self.owner_role, permission__code="employees.deactivate").delete()
        with self.assertRaises(EmployeeDeactivationDenied):
            self.deactivate()

    def test_owner_cannot_deactivate_themselves(self):
        with self.assertRaises(EmployeeDeactivationDenied):
            self.deactivate(target=self.owner_membership)
        self.owner_membership.refresh_from_db()
        self.assertTrue(self.owner_membership.is_active)

    def test_owner_can_deactivate_another_owner_but_cannot_deactivate_self(self):
        second = User.objects.create_user(email="deactivate-owner-two@example.test", password="test-password", name="Owner Two", number="deact-4")
        second_membership = Membership.objects.create(user=second, business=self.business, role=self.owner_role, is_active=True)
        self.assertEqual(self.deactivate(target=second_membership), second_membership.pk)
        second_membership.refresh_from_db()
        self.assertFalse(second_membership.is_active)
        with self.assertRaises(EmployeeDeactivationDenied):
            self.deactivate(target=self.owner_membership)

    def test_role_change_after_confirmation_requires_new_confirmation(self):
        manager_role = Role.objects.create(business=self.business, name="Manager", code=RoleCode.MANAGER, is_system=True)
        expected = self.employee_membership.role_id
        self.employee_membership.role = manager_role
        self.employee_membership.save(update_fields=("role",))
        with self.assertRaises(EmployeeDeactivationConflict):
            self.deactivate(expected_role_id=expected)

    def test_inactive_and_cross_business_targets_are_unavailable(self):
        self.employee_membership.is_active = False
        self.employee_membership.save(update_fields=("is_active",))
        with self.assertRaises(EmployeeDeactivationUnavailable):
            self.deactivate()
        foreign = Membership.objects.create(user=self.employee, business=self.other_business, role=self.foreign_role, is_active=True)
        with self.assertRaises(EmployeeDeactivationUnavailable):
            self.deactivate(target=foreign)


@skipUnless(connection.vendor == "postgresql", "PostgreSQL row-lock behavior is required")
class ConcurrentOwnerDeactivationTests(TransactionTestCase):
    reset_sequences = True

    def setUp(self):
        self.business = Business.objects.create(name="Concurrent Owner Cafe", slug="concurrent-owner-cafe")
        self.owner_role = Role.objects.create(business=self.business, name="Owner", code=RoleCode.OWNER, is_system=True)
        self.owner_a = User.objects.create_user(email="concurrent-owner-a@example.test", password="test-password", name="A", number="deact-5")
        self.owner_b = User.objects.create_user(email="concurrent-owner-b@example.test", password="test-password", name="B", number="deact-6")
        self.membership_a = Membership.objects.create(user=self.owner_a, business=self.business, role=self.owner_role, is_active=True)
        self.membership_b = Membership.objects.create(user=self.owner_b, business=self.business, role=self.owner_role, is_active=True)
        # TransactionTestCase flushes migrated reference rows before each test.
        permission, _ = Permission.objects.get_or_create(
            code="employees.deactivate", defaults={"name": "Deactivate Employee Memberships"},
        )
        RolePermission.objects.get_or_create(role=self.owner_role, permission=permission)

    def test_concurrent_mutual_owner_deactivation_never_removes_both_owners(self):
        barrier = Barrier(2)

        def attempt(actor_id, target_id):
            close_old_connections()
            try:
                barrier.wait(timeout=10)
                DeactivateEmployee(DjangoEmployeeDeactivationRepository()).execute(
                    actor_id=actor_id, business_id=self.business.pk,
                    membership_id=target_id, expected_current_role_id=self.owner_role.pk,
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
            role__is_system=True,
        ).count(), 1)
