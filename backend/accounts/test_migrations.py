from importlib import import_module

from django.apps import apps
from django.core.management.color import no_style
from django.db import connection
from django.test import SimpleTestCase, TransactionTestCase

from accounts.models import Business, Permission, Role, RolePermission


class PurchasePermissionMigrationTests(SimpleTestCase):
    def test_purchase_permission_data_migration_is_explicitly_irreversible(self):
        migration_module = import_module(
            "accounts.migrations.0009_purchase_rbac_permissions"
        )
        operation = migration_module.Migration.operations[0]

        self.assertIsNone(operation.reverse_code)


class PurchasePermissionMigrationForwardTests(TransactionTestCase):
    reset_sequences = True

    def test_forward_migration_grants_are_scoped_and_idempotent(self):
        migration_module = import_module(
            "accounts.migrations.0009_purchase_rbac_permissions"
        )
        businesses = [
            Business.objects.create(name="Purchase migration business one"),
            Business.objects.create(name="Purchase migration business two"),
        ]
        roles_by_business = {}
        for business in businesses:
            roles_by_business[business.id] = {}
            for code in ("OWNER", *migration_module.ROLE_GRANTS):
                roles_by_business[business.id][code] = Role.objects.create(
                    business=business,
                    name=code.title(),
                    code=code,
                    is_system=True,
                )

        custom_business = Business.objects.create(
            name="Purchase migration custom business"
        )
        custom_owner = Role.objects.create(
            business=custom_business,
            name="Custom owner",
            code="OWNER",
            is_system=False,
        )
        global_manager = Role.objects.create(
            business=None,
            name="Global manager",
            code="MANAGER",
            is_system=True,
        )
        unrelated_permission = Permission.objects.create(
            name="Unrelated permission",
            code="test.unrelated.permission",
        )
        custom_assignment = RolePermission.objects.create(
            role=custom_owner,
            permission=unrelated_permission,
        )

        operation = migration_module.Migration.operations[0]
        with connection.schema_editor() as schema_editor:
            operation.code(apps, schema_editor)

        permissions = Permission.objects.filter(
            code__in=migration_module.PURCHASE_PERMISSIONS
        )
        self.assertEqual(
            permissions.count(),
            len(migration_module.PURCHASE_PERMISSIONS),
        )
        self.assertEqual(
            dict(permissions.values_list("code", "name")),
            migration_module.PURCHASE_PERMISSIONS,
        )

        sensitive_permissions = {
            "purchase.requisition.approve",
            "purchase.order.dispatch",
            "purchase.order.cancel",
            "purchase.invoice.approve",
            "purchase.invoice.post",
            "purchase.invoice.cancel",
            "purchase.payment.create",
            "purchase.payment.allocate",
        }
        for business in businesses:
            for role_code, expected_codes in migration_module.ROLE_GRANTS.items():
                role = roles_by_business[business.id][role_code]
                actual_codes = set(
                    role.role_permissions.values_list("permission__code", flat=True)
                )
                self.assertEqual(actual_codes, expected_codes)
                self.assertTrue(sensitive_permissions.isdisjoint(actual_codes))

            owner = roles_by_business[business.id]["OWNER"]
            self.assertEqual(
                set(owner.role_permissions.values_list("permission__code", flat=True)),
                set(migration_module.PURCHASE_PERMISSIONS),
            )

        self.assertEqual(
            set(custom_owner.role_permissions.values_list("permission__code", flat=True)),
            {unrelated_permission.code},
        )
        self.assertFalse(global_manager.role_permissions.exists())
        self.assertTrue(RolePermission.objects.filter(pk=custom_assignment.pk).exists())

        permission_count = Permission.objects.count()
        assignment_count = RolePermission.objects.count()
        with connection.schema_editor() as schema_editor:
            operation.code(apps, schema_editor)

        self.assertEqual(Permission.objects.count(), permission_count)
        self.assertEqual(RolePermission.objects.count(), assignment_count)


class InventoryMasterPermissionMigrationTests(SimpleTestCase):
    def test_inventory_master_permission_migration_is_non_destructive_on_reverse(self):
        migration_module = import_module(
            "accounts.migrations.0010_inventory_master_permissions"
        )
        operation = migration_module.Migration.operations[0]
        self.assertIsNotNone(operation.reverse_code)


class InventoryMasterPermissionMigrationForwardTests(TransactionTestCase):
    reset_sequences = True

    def test_master_permissions_are_added_only_to_system_owners_and_managers(self):
        migration_module = import_module(
            "accounts.migrations.0010_inventory_master_permissions"
        )
        businesses = [
            Business.objects.create(name="Inventory permission business one"),
            Business.objects.create(name="Inventory permission business two"),
        ]
        roles = {}
        for business in businesses:
            roles[business.pk] = {
                code: Role.objects.create(
                    business=business,
                    name=code.title(),
                    code=code,
                    is_system=True,
                )
                for code in ("OWNER", "MANAGER", "CASHIER")
            }
        custom_owner = Role.objects.create(
            business=businesses[0], name="Custom owner", code="CUSTOM_OWNER", is_system=False
        )
        with connection.cursor() as cursor:
            for statement in connection.ops.sequence_reset_sql(no_style(), [Permission]):
                cursor.execute(statement)
        unrelated = Permission.objects.create(name="Unrelated", code="test.unrelated")
        RolePermission.objects.create(role=custom_owner, permission=unrelated)
        operation = migration_module.Migration.operations[0]

        with connection.schema_editor() as schema_editor:
            operation.code(apps, schema_editor)

        expected = set(migration_module.PERMISSIONS)
        for business in businesses:
            owner_codes = set(
                roles[business.pk]["OWNER"].role_permissions.values_list(
                    "permission__code", flat=True
                )
            )
            manager_codes = set(
                roles[business.pk]["MANAGER"].role_permissions.values_list(
                    "permission__code", flat=True
                )
            )
            cashier_codes = set(
                roles[business.pk]["CASHIER"].role_permissions.values_list(
                    "permission__code", flat=True
                )
            )
            self.assertTrue(expected.issubset(owner_codes))
            self.assertEqual(manager_codes, expected)
            self.assertTrue(expected.isdisjoint(cashier_codes))
        self.assertEqual(
            set(custom_owner.role_permissions.values_list("permission__code", flat=True)),
            {unrelated.code},
        )

        counts = (Permission.objects.count(), RolePermission.objects.count())
        with connection.schema_editor() as schema_editor:
            operation.code(apps, schema_editor)
        self.assertEqual((Permission.objects.count(), RolePermission.objects.count()), counts)


class TaxPolicyPermissionMigrationTests(SimpleTestCase):
    def test_tax_policy_permission_migration_has_a_scoped_reverse(self):
        migration_module = import_module(
            "accounts.migrations.0024_tax_policy_rbac_permissions"
        )
        operation = migration_module.Migration.operations[0]

        self.assertIsNotNone(operation.reverse_code)


class TaxPolicyPermissionMigrationForwardTests(TransactionTestCase):
    reset_sequences = True

    def test_permissions_are_granted_only_to_system_business_owners_and_are_idempotent(self):
        migration_module = import_module(
            "accounts.migrations.0024_tax_policy_rbac_permissions"
        )
        business = Business.objects.create(name="Tax policy permission business")
        owner = Role.objects.create(
            business=business, name="Owner", code="OWNER", is_system=True
        )
        manager = Role.objects.create(
            business=business, name="Manager", code="MANAGER", is_system=True
        )
        custom_owner = Role.objects.create(
            business=business, name="Custom owner", code="CUSTOM_OWNER", is_system=False
        )
        global_owner = Role.objects.create(
            business=None, name="Global owner", code="OWNER", is_system=True
        )
        unrelated = Permission.objects.create(
            name="Unrelated permission", code="test.tax_policy_unrelated"
        )
        RolePermission.objects.create(role=custom_owner, permission=unrelated)

        operation = migration_module.Migration.operations[0]
        with connection.schema_editor() as schema_editor:
            operation.code(apps, schema_editor)

        expected = set(migration_module.TAX_POLICY_PERMISSIONS)
        owner_codes = set(
            owner.role_permissions.values_list("permission__code", flat=True)
        )
        self.assertSetEqual(owner_codes, expected)
        self.assertFalse(manager.role_permissions.exists())
        self.assertSetEqual(
            set(custom_owner.role_permissions.values_list("permission__code", flat=True)),
            {unrelated.code},
        )
        self.assertFalse(global_owner.role_permissions.exists())

        counts = (Permission.objects.count(), RolePermission.objects.count())
        with connection.schema_editor() as schema_editor:
            operation.code(apps, schema_editor)
        self.assertEqual(
            (Permission.objects.count(), RolePermission.objects.count()), counts
        )

        with connection.schema_editor() as schema_editor:
            operation.reverse_code(apps, schema_editor)
        self.assertSetEqual(
            set(Permission.objects.filter(code__in=expected).values_list("code", flat=True)),
            expected,
        )
        self.assertSetEqual(
            set(owner.role_permissions.filter(
                permission__code__in=expected
            ).values_list("permission__code", flat=True)),
            expected,
        )
        self.assertTrue(
            RolePermission.objects.filter(
                role=custom_owner, permission=unrelated
            ).exists()
        )
