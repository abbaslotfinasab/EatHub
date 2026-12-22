"""Canonical, tenant-locked employee membership deactivation service."""
from django.db import transaction

from accounts.enums import RoleCode
from accounts.models import Business, Membership, RolePermission
from core.enums import PermissionCode


class EmployeeDeactivationError(Exception):
    """Base error for safe employee deactivation."""


class EmployeeDeactivationDenied(EmployeeDeactivationError):
    """The actor lacks current owner authority or targets themselves."""


class EmployeeDeactivationUnavailable(EmployeeDeactivationError):
    """The business or target membership is unavailable."""


class EmployeeDeactivationConflict(EmployeeDeactivationError):
    """The requested deactivation violates a business invariant."""


class DeactivateEmployee:
    """Deactivate one membership under the shared business lifecycle lock."""

    def execute(
        self, *, actor_id: int, business_id: int, membership_id: int,
        expected_active: bool, expected_current_role_id: int,
    ) -> int:
        if any(
            type(value) is not int or value < 1
            for value in (actor_id, business_id, membership_id, expected_current_role_id)
        ) or type(expected_active) is not bool:
            raise ValueError("Invalid employee deactivation arguments.")

        with transaction.atomic():
            business = Business.objects.select_for_update(of=("self",)).filter(
                pk=business_id, is_active=True
            ).first()
            if business is None:
                raise EmployeeDeactivationUnavailable()

            # All same-business membership lifecycle writes lock Business first.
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
                raise EmployeeDeactivationDenied()
            if (
                actor_membership.role.business_id != business.pk
                or actor_membership.role.is_system is not True
                or not RolePermission.objects.filter(
                    role_id=actor_membership.role_id,
                    permission__code=PermissionCode.EMPLOYEES_MANAGE,
                ).exists()
            ):
                raise EmployeeDeactivationDenied()

            if membership_id == actor_membership.pk:
                raise EmployeeDeactivationDenied()

            target = Membership.objects.select_for_update(of=("self",)).filter(
                pk=membership_id,
                business_id=business.pk,
                is_active=True,
                user__is_active=True,
            ).select_related("role").first()
            if target is None or target.role.business_id != business.pk:
                raise EmployeeDeactivationUnavailable()
            if target.is_active is not expected_active or not expected_active or target.role_id != expected_current_role_id:
                raise EmployeeDeactivationConflict(
                    "The employee membership or role changed after confirmation; request a new confirmation."
                )

            if target.role.code == RoleCode.OWNER:
                active_owners = Membership.objects.filter(
                    business_id=business.pk,
                    is_active=True,
                    user__is_active=True,
                    role__code=RoleCode.OWNER,
                    role__is_system=True,
                    role__business_id=business.pk,
                ).count()
                if active_owners <= 1:
                    raise EmployeeDeactivationConflict(
                        "The last active business owner cannot be deactivated."
                    )

            target.is_active = False
            target.save(update_fields=("is_active", "updated_at"))
            return target.pk
