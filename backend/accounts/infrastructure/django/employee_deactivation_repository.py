from django.db import transaction

from accounts.application.deactivate_employee import (
    EmployeeDeactivationConflict,
    EmployeeDeactivationDenied,
    EmployeeDeactivationUnavailable,
)
from accounts.enums import RoleCode
from accounts.models import Business, Membership, Permission, Role, RolePermission


class DjangoEmployeeDeactivationRepository:
    """Atomically deactivate a membership under the shared Business lifecycle lock."""

    @transaction.atomic
    def deactivate_employee(
        self, *, actor_id: int, business_id: int, membership_id: int,
        expected_current_role_id: int,
    ) -> int:
        business = Business.objects.select_for_update(of=("self",)).filter(
            pk=business_id, is_active=True,
        ).first()
        if business is None:
            raise EmployeeDeactivationUnavailable()

        actor_membership = Membership.objects.select_for_update(of=("self",)).filter(
            user_id=actor_id, business_id=business_id, is_active=True,
            user__is_active=True, business__is_active=True,
        ).first()
        if actor_membership is None:
            raise EmployeeDeactivationDenied()
        owner_role = Role.objects.select_for_update(of=("self",)).filter(
            pk=actor_membership.role_id, business_id=business_id,
            code=RoleCode.OWNER, is_system=True,
        ).first()
        if owner_role is None:
            raise EmployeeDeactivationDenied()

        permission = Permission.objects.filter(code="employees.deactivate").first()
        grant = None if permission is None else RolePermission.objects.select_for_update(of=("self",)).filter(
            role_id=owner_role.pk, permission_id=permission.pk,
        ).first()
        if grant is None:
            raise EmployeeDeactivationDenied()

        if membership_id == actor_membership.pk:
            raise EmployeeDeactivationDenied()

        target = Membership.objects.select_for_update(of=("self",)).filter(
            pk=membership_id, business_id=business_id, is_active=True,
            user__is_active=True, business__is_active=True,
        ).first()
        if target is None:
            raise EmployeeDeactivationUnavailable()
        if target.role_id != expected_current_role_id:
            raise EmployeeDeactivationConflict(
                "The employee's role changed after confirmation; request a new confirmation."
            )
        target_role = Role.objects.select_for_update(of=("self",)).filter(
            pk=target.role_id, business_id=business_id,
        ).first()
        if target_role is None:
            raise EmployeeDeactivationUnavailable()

        if target_role.code == RoleCode.OWNER and target_role.is_system:
            active_owners = Membership.objects.filter(
                business_id=business_id, is_active=True, user__is_active=True,
                role__business_id=business_id, role__code=RoleCode.OWNER,
                role__is_system=True,
            ).count()
            if active_owners <= 1:
                raise EmployeeDeactivationConflict(
                    "The last active business Owner cannot be deactivated."
                )

        target.is_active = False
        target.save(update_fields=("is_active", "updated_at"))
        return target.pk
