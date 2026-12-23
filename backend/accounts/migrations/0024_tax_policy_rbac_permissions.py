from django.db import migrations


TAX_POLICY_PERMISSIONS = {
    "tax.policy.view": "View Tax Policy",
    "tax.policy.manage": "Manage Tax Policy Drafts",
    "tax.policy.publish": "Publish and Retire Tax Policy",
}


def grant_tax_policy_permissions(apps, schema_editor):
    Permission = apps.get_model("accounts", "Permission")
    Role = apps.get_model("accounts", "Role")
    RolePermission = apps.get_model("accounts", "RolePermission")
    database = schema_editor.connection.alias

    permissions = {}
    for code, name in TAX_POLICY_PERMISSIONS.items():
        permission, _ = Permission.objects.using(database).get_or_create(
            code=code,
            defaults={"name": name},
        )
        permissions[code] = permission

    owner_roles = Role.objects.using(database).filter(
        business__isnull=False,
        code="OWNER",
        is_system=True,
    )
    for role in owner_roles.iterator():
        for permission in permissions.values():
            RolePermission.objects.using(database).get_or_create(
                role_id=role.pk,
                permission_id=permission.pk,
            )


def reverse_tax_policy_permissions(apps, schema_editor):
    # Deliberately preserve both grants and catalog rows. There is no reliable
    # way to distinguish assignments created by this migration from later
    # operator-managed assignments, so reversal must not revoke permissions.
    return None


class Migration(migrations.Migration):
    dependencies = [
        ("accounts", "0023_business_currency_code"),
    ]

    operations = [
        migrations.RunPython(
            grant_tax_policy_permissions,
            reverse_tax_policy_permissions,
        ),
    ]
