from django.db import transaction

from accounts.application.employee_role_update import (
    EmployeeRoleUpdateDenied,
    EmployeeRoleUpdateUnavailable,
)
from accounts.models import Business, Membership, Permission, Role, RolePermission


class DjangoEmployeeRoleUpdateRepository:
    """Atomic Owner-only employee role change with tenant-root-first locking."""

    @transaction.atomic
    def update_employee_role(
        self, *, actor_id: int, business_id: int, membership_id: int, role_id: int
    ) -> None:
        business = Business.objects.select_for_update(of=("self",)).filter(
            pk=business_id, is_active=True,
        ).first()
        if business is None:
            raise EmployeeRoleUpdateUnavailable()

        actor_membership = Membership.objects.select_for_update(of=("self",)).filter(
            user_id=actor_id, user__is_active=True, business_id=business_id,
            business__is_active=True, is_active=True,
        ).first()
        if actor_membership is None:
            raise EmployeeRoleUpdateDenied()
        owner_role = Role.objects.select_for_update(of=("self",)).filter(
            pk=actor_membership.role_id, business_id=business_id,
            code="OWNER", is_system=True,
        ).first()
        if owner_role is None:
            raise EmployeeRoleUpdateDenied()
        permission = Permission.objects.filter(code="employees.update").first()
        grant = None if permission is None else RolePermission.objects.select_for_update(of=("self",)).filter(
            role_id=owner_role.pk, permission_id=permission.pk,
        ).first()
        if grant is None:
            raise EmployeeRoleUpdateDenied()

        target = Membership.objects.select_for_update(of=("self",)).filter(
            pk=membership_id, business_id=business_id, business__is_active=True,
            is_active=True, user__is_active=True,
        ).first()
        if target is None:
            raise EmployeeRoleUpdateUnavailable()
        current_role = Role.objects.select_for_update(of=("self",)).filter(
            pk=target.role_id, business_id=business_id,
        ).first()
        new_role = Role.objects.select_for_update(of=("self",)).filter(
            pk=role_id, business_id=business_id,
        ).first()
        if current_role is None or current_role.code == "OWNER":
            raise EmployeeRoleUpdateDenied()
        if new_role is None or new_role.code == "OWNER":
            raise EmployeeRoleUpdateUnavailable()
        target.role_id = new_role.pk
        target.save(update_fields=("role", "updated_at"))
