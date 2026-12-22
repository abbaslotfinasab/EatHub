"""Canonical, tenant-locked employee role mutation service."""
from django.db import transaction

from accounts.enums import RoleCode
from accounts.models import Business, Membership, Role, RolePermission
from core.enums import PermissionCode


class EmployeeRoleChangeError(Exception):
    """Base error for safe employee role changes."""


class EmployeeRoleChangeDenied(EmployeeRoleChangeError):
    """The actor lacks current owner authority."""


class EmployeeRoleChangeUnavailable(EmployeeRoleChangeError):
    """The business, member, or role is unavailable."""


class EmployeeRoleChangeConflict(EmployeeRoleChangeError):
    """The requested role transition violates a business invariant."""


class UpdateEmployeeRole:
    """Change one active member's role under a serialized business transaction."""

    def execute(
        self, *, actor_id: int, business_id: int, membership_id: int,
        role_id: int, expected_current_role_id: int,
    ) -> int:
        if any(
            type(value) is not int or value < 1
            for value in (actor_id, business_id, membership_id, role_id, expected_current_role_id)
        ):
            raise ValueError("Invalid employee role change identifiers.")

        with transaction.atomic():
            business = Business.objects.select_for_update(of=("self",)).filter(
                pk=business_id, is_active=True
            ).first()
            if business is None:
                raise EmployeeRoleChangeUnavailable()

            # The business lock serializes same-business membership lifecycle writes; lock the actor before the target.
            actor_membership = (
                Membership.objects.select_for_update(of=("self",))
                .filter(
                    business_id=business.pk,
                    user_id=actor_id,
                    is_active=True,
                    user__is_active=True,
                )
                .select_related("role")
                .first()
            )
            if actor_membership is None or actor_membership.role.code != RoleCode.OWNER:
                raise EmployeeRoleChangeDenied()
            if actor_membership.role.business_id != business.pk or not RolePermission.objects.filter(
                role_id=actor_membership.role_id,
                permission__code=PermissionCode.EMPLOYEES_MANAGE,
            ).exists():
                raise EmployeeRoleChangeDenied()

            target = Membership.objects.select_for_update(of=("self",)).filter(
                pk=membership_id,
                business_id=business.pk,
                is_active=True,
                user__is_active=True,
            ).select_related("role").first()
            if target is None:
                raise EmployeeRoleChangeUnavailable()

            role = Role.objects.select_for_update(of=("self",)).filter(
                pk=role_id, business_id=business.pk
            ).first()
            if role is None or role.code == RoleCode.OWNER:
                raise EmployeeRoleChangeUnavailable()
            if target.role_id != expected_current_role_id:
                raise EmployeeRoleChangeConflict(
                    "The employee's role changed after confirmation; request a new confirmation."
                )
            if target.role_id == role.pk:
                raise EmployeeRoleChangeConflict("The employee already has this role.")

            if target.role.code == RoleCode.OWNER:
                active_owners = Membership.objects.filter(
                    business_id=business.pk,
                    is_active=True,
                    user__is_active=True,
                    role__code=RoleCode.OWNER,
                    role__business_id=business.pk,
                ).count()
                if active_owners <= 1:
                    raise EmployeeRoleChangeConflict("The last active business owner cannot be demoted.")

            target.role = role
            target.save(update_fields=("role", "updated_at"))
            return target.pk
