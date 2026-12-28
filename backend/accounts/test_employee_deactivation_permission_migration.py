import importlib
from types import SimpleNamespace

from django.apps import apps
from django.db import connection
from django.test import TestCase

from accounts.infrastructure.django.rbac_initializer import DjangoRBACInitializer
from accounts.models import Business, Permission, Role, RolePermission


class EmployeeDeactivationPermissionMigrationTests(TestCase):
    def test_permission_is_granted_only_to_system_owner_roles(self):
        migration = importlib.import_module("accounts.migrations.0023_owner_employee_deactivation_permission")
        business = Business.objects.create(name="Deactivation Permission Cafe", slug="deactivation-permission-cafe")
        owner = Role.objects.create(business=business, name="Owner", code="OWNER", is_system=True)
        manager = Role.objects.create(business=business, name="Manager", code="MANAGER", is_system=True)
        custom = Role.objects.create(business=business, name="Custom", code="CUSTOM", is_system=False)
        permission = Permission.objects.get(code="employees.deactivate")
        RolePermission.objects.get_or_create(role=manager, permission=permission)
        RolePermission.objects.get_or_create(role=custom, permission=permission)
        migration.grant_owner_only(apps, SimpleNamespace(connection=connection))
        self.assertTrue(RolePermission.objects.filter(role=owner, permission=permission).exists())
        self.assertFalse(RolePermission.objects.filter(role=manager, permission=permission).exists())
        self.assertFalse(RolePermission.objects.filter(role=custom, permission=permission).exists())

    def test_new_business_rbac_grants_permission_to_owner_only(self):
        business = Business.objects.create(name="New Deactivation Cafe", slug="new-deactivation-cafe")
        DjangoRBACInitializer.initialize(business)
        permission = Permission.objects.get(code="employees.deactivate")
        owner = Role.objects.get(business=business, code="OWNER")
        manager = Role.objects.get(business=business, code="MANAGER")
        self.assertTrue(RolePermission.objects.filter(role=owner, permission=permission).exists())
        self.assertFalse(RolePermission.objects.filter(role=manager, permission=permission).exists())
