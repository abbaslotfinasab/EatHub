from django.db import migrations

PERMISSION_CODE = "employees.deactivate"


def grant_owner_only(apps, schema_editor):
    database = schema_editor.connection.alias
    Permission = apps.get_model("accounts", "Permission")
    Role = apps.get_model("accounts", "Role")
    RolePermission = apps.get_model("accounts", "RolePermission")
    permission, _ = Permission.objects.using(database).get_or_create(
        code=PERMISSION_CODE, defaults={"name": "Deactivate Employee Memberships"},
    )
    owners = Role.objects.using(database).filter(is_system=True, code="OWNER")
    non_owners = Role.objects.using(database).exclude(is_system=True, code="OWNER")
    for role in owners.iterator():
        RolePermission.objects.using(database).get_or_create(role_id=role.pk, permission_id=permission.pk)
    RolePermission.objects.using(database).filter(role__in=non_owners, permission_id=permission.pk).delete()


def revoke_permission(apps, schema_editor):
    database = schema_editor.connection.alias
    Permission = apps.get_model("accounts", "Permission")
    RolePermission = apps.get_model("accounts", "RolePermission")
    try:
        permission = Permission.objects.using(database).get(code=PERMISSION_CODE)
    except Permission.DoesNotExist:
        return
    RolePermission.objects.using(database).filter(permission_id=permission.pk).delete()
    permission.delete(using=database)


class Migration(migrations.Migration):
    dependencies = [("accounts", "0022_owner_employee_role_update_permission")]
    operations = [migrations.RunPython(grant_owner_only, revoke_permission)]
