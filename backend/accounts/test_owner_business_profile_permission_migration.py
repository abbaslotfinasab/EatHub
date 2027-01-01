import importlib
from types import SimpleNamespace

from django.apps import apps
from django.db import connection
from django.test import TestCase

from accounts.models import Business, Permission, Role, RolePermission


class OwnerBusinessProfilePermissionMigrationTests(TestCase):
    def test_permission_is_granted_only_to_system_owner_roles(self):
        migration = importlib.import_module(
            "accounts.migrations.0021_owner_business_profile_permission"
        )
        business = Business.objects.create(name="Migration Cafe", slug="migration-cafe")
        owner = Role.objects.create(
            business=business,
            name="Owner",
            code="OWNER",
            is_system=True,
        )
        manager = Role.objects.create(
            business=business,
            name="Manager",
            code="MANAGER",
            is_system=True,
        )
        custom = Role.objects.create(
            business=business,
            name="Custom",
            code="CUSTOM",
            is_system=False,
        )
        permission, _ = Permission.objects.get_or_create(
            code="business.profile.update",
            defaults={"name": "Update Business Profile"},
        )
        RolePermission.objects.create(role=manager, permission=permission)
        RolePermission.objects.create(role=custom, permission=permission)

        migration.grant_owner_only(
            apps,
            SimpleNamespace(connection=connection),
        )

        self.assertTrue(RolePermission.objects.filter(role=owner, permission=permission).exists())
        self.assertFalse(RolePermission.objects.filter(role=manager, permission=permission).exists())
        self.assertFalse(RolePermission.objects.filter(role=custom, permission=permission).exists())
