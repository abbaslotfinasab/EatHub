from django.db import transaction

from accounts.application.business_profile_update_result import BusinessProfileUpdatePersistenceResult
from accounts.application.update_business_profile import BusinessProfileAccessDeniedError
from accounts.models import Business, Membership, Permission, Role, RolePermission

_PROFILE_UPDATE_PERMISSION = "business.profile.update"


class DjangoBusinessProfileUpdateRepository:
    """Lock the tenant root and revalidate the active Owner's live RBAC grant."""

    @transaction.atomic
    def update_profile(self, *, actor_id: int, business_id: int, changes: dict[str, object]) -> BusinessProfileUpdatePersistenceResult | None:
        # Business lifecycle writers lock the tenant root first. This makes the
        # active-state check and the profile mutation serialize with deactivation.
        business = Business.objects.select_for_update(of=("self",)).filter(pk=business_id, is_active=True).first()
        if business is None:
            return None

        membership = Membership.objects.select_for_update(of=("self",)).filter(
            user_id=actor_id, user__is_active=True, business_id=business_id, is_active=True,
        ).first()
        if membership is None:
            raise BusinessProfileAccessDeniedError()

        role = Role.objects.select_for_update(of=("self",)).filter(
            pk=membership.role_id, business_id=business_id, code="OWNER",
        ).first()
        if role is None:
            raise BusinessProfileAccessDeniedError()

        # Text-profile writes are the new confirmed capability and require a
        # system Owner plus the live granular RBAC grant. Logo uploads remain
        # on the pre-existing REST-only owner path with its existing role-code
        # check; they are deliberately excluded from MCP confirmation payloads.
        if any(field in changes for field in ("name", "number", "address")):
            if not role.is_system:
                raise BusinessProfileAccessDeniedError()
            permission = Permission.objects.filter(code=_PROFILE_UPDATE_PERMISSION).first()
            if permission is None:
                raise BusinessProfileAccessDeniedError()
            granted = RolePermission.objects.select_for_update(of=("self",)).filter(
                role_id=role.pk, permission_id=permission.pk,
            ).exists()
            if not granted:
                raise BusinessProfileAccessDeniedError()

        previous_logo_path = business.logo.name if business.logo else None
        update_fields: list[str] = []
        for field in ("name", "number", "address", "default_currency"):
            if field in changes:
                setattr(business, field, changes[field])
                update_fields.append(field)
        if "logo_path" in changes:
            business.logo = changes["logo_path"]
            update_fields.append("logo")
        if update_fields:
            update_fields.append("updated_at")
            business.save(update_fields=update_fields)
        return BusinessProfileUpdatePersistenceResult(previous_logo_path=previous_logo_path)
