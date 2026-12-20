"""Account-bound invitation lifecycle; no email delivery or bearer tokens."""
from datetime import timedelta

from django.db import transaction
from django.utils import timezone

from accounts.enums import InvitationStatus, RoleCode
from accounts.models import Business, Invitation, Membership, Role, RolePermission, User
from core.enums import PermissionCode


class InvitationError(Exception):
    """Base invitation lifecycle error."""


class InvitationAccessDenied(InvitationError):
    """The authenticated principal is not authorized for this operation."""


class InvitationUnavailable(InvitationError):
    """The invitation or target account is unavailable."""


class InvitationConflict(InvitationError):
    """The requested invitation transition is not valid."""


class InvitationLifecycle:
    """Canonical application service for in-app, account-targeted invitations."""

    @staticmethod
    def _require_employee_admin(*, actor_id: int, business_id: int) -> None:
        membership = (
            Membership.objects.select_for_update(of=("self",))
            .select_related("business", "role")
            .filter(
                user_id=actor_id,
                business_id=business_id,
                is_active=True,
                business__is_active=True,
            )
            .first()
        )
        if membership is None or membership.role.code != RoleCode.OWNER:
            raise InvitationAccessDenied()
        if membership.role.business_id != business_id:
            raise InvitationAccessDenied()
        if not RolePermission.objects.filter(
            role_id=membership.role_id,
            permission__code=PermissionCode.EMPLOYEES_CREATE,
        ).exists():
            raise InvitationAccessDenied()

    def create(
        self, *, actor_id: int, business_id: int, email: str, role_id: int
    ) -> Invitation:
        normalized_email = email.strip().casefold()
        with transaction.atomic():
            business = Business.objects.select_for_update(of=("self",)).filter(
                pk=business_id, is_active=True
            ).first()
            if business is None:
                raise InvitationUnavailable()
            self._require_employee_admin(actor_id=actor_id, business_id=business_id)
            invited_user = User.objects.filter(
                email__iexact=normalized_email, is_active=True
            ).first()
            # Keep the response generic: do not expose whether an account exists.
            if invited_user is None or invited_user.pk == actor_id:
                raise InvitationUnavailable()
            now = timezone.now()
            expired_pending = Invitation.objects.select_for_update(of=("self",)).filter(
                business_id=business_id,
                invited_user_id=invited_user.pk,
                status=InvitationStatus.PENDING,
                expires_at__lte=now,
            )
            expired_pending.update(status=InvitationStatus.EXPIRED, updated_at=now)
            role = Role.objects.filter(
                pk=role_id, business_id=business_id
            ).first()
            if role is None or role.code == RoleCode.OWNER:
                raise InvitationUnavailable()
            if Membership.objects.filter(
                user_id=invited_user.pk, business_id=business_id, is_active=True
            ).exists():
                raise InvitationConflict("The account is already a business member.")
            if Invitation.objects.filter(
                business_id=business_id,
                invited_user_id=invited_user.pk,
                status=InvitationStatus.PENDING,
            ).exists():
                raise InvitationConflict("A pending invitation already exists.")
            return Invitation.objects.create(
                business=business,
                invited_user=invited_user,
                email=invited_user.email,
                role=role,
                invited_by_id=actor_id,
                expires_at=timezone.now() + timedelta(days=14),
                status=InvitationStatus.PENDING,
            )

    def list_my_pending(self, *, user_id: int) -> tuple[Invitation, ...]:
        """Return all pending invitations for legacy application callers.

        New transport adapters should use list_my_pending_page to keep responses
        bounded and expose pagination metadata.
        """
        now = timezone.now()
        return tuple(
            Invitation.objects.select_related("business", "role")
            .filter(
                invited_user_id=user_id,
                status=InvitationStatus.PENDING,
                expires_at__gt=now,
                business__is_active=True,
            )
            .order_by("created_at", "pk")
        )

    def list_my_pending_page(
        self, *, user_id: int, page: int = 1, page_size: int = 100
    ) -> tuple[tuple[Invitation, ...], bool]:
        """Return one bounded inbox page and whether another page exists."""
        if isinstance(page, bool) or not isinstance(page, int) or page < 1:
            raise ValueError("page must be a positive integer")
        if (
            isinstance(page_size, bool)
            or not isinstance(page_size, int)
            or not 1 <= page_size <= 100
        ):
            raise ValueError("page_size must be between 1 and 100")

        now = timezone.now()
        offset = (page - 1) * page_size
        rows = tuple(
            Invitation.objects.select_related("business", "role")
            .filter(
                invited_user_id=user_id,
                status=InvitationStatus.PENDING,
                expires_at__gt=now,
                business__is_active=True,
            )
            .order_by("created_at", "pk")[offset : offset + page_size + 1]
        )
        return rows[:page_size], len(rows) > page_size

    def accept(self, *, user_id: int, invitation_id: int) -> int:
        expired = False
        membership_id = None
        with transaction.atomic():
            invitation_stub = Invitation.objects.filter(pk=invitation_id).values(
                "business_id"
            ).first()
            if invitation_stub is None:
                raise InvitationUnavailable()
            business = Business.objects.select_for_update(of=("self",)).filter(
                pk=invitation_stub["business_id"], is_active=True
            ).first()
            if business is None:
                raise InvitationUnavailable()
            invitation = Invitation.objects.select_for_update(of=("self",)).filter(
                pk=invitation_id,
                business_id=business.pk,
                invited_user_id=user_id,
            ).first()
            if invitation is None:
                raise InvitationUnavailable()
            now = timezone.now()
            if invitation.status != InvitationStatus.PENDING:
                raise InvitationConflict("Invitation is no longer pending.")
            if invitation.expires_at is None or invitation.expires_at <= now:
                invitation.status = InvitationStatus.EXPIRED
                invitation.save(update_fields=("status", "updated_at"))
                expired = True
            else:
                role = Role.objects.filter(
                    pk=invitation.role_id, business_id=business.pk
                ).first()
                if role is None or role.code == RoleCode.OWNER:
                    raise InvitationUnavailable()
                membership = Membership.objects.select_for_update(of=("self",)).filter(
                    user_id=user_id, business_id=business.pk
                ).first()
                if membership is None:
                    membership = Membership.objects.create(
                        user_id=user_id,
                        business=business,
                        role=role,
                        is_active=True,
                    )
                else:
                    if membership.is_active:
                        raise InvitationConflict("The account is already a business member.")
                    membership.role = role
                    membership.is_active = True
                    membership.save(update_fields=("role", "is_active", "updated_at"))
                invitation.status = InvitationStatus.ACCEPTED
                invitation.accepted_by_id = user_id
                invitation.accepted_at = now
                invitation.save(update_fields=(
                    "status", "accepted_by", "accepted_at", "updated_at"
                ))
                membership_id = membership.pk
        if expired:
            raise InvitationConflict("Invitation has expired.")
        return membership_id

    def decline(self, *, user_id: int, invitation_id: int) -> None:
        expired = False
        with transaction.atomic():
            invitation_stub = Invitation.objects.filter(pk=invitation_id).values(
                "business_id"
            ).first()
            if invitation_stub is None:
                raise InvitationUnavailable()
            Business.objects.select_for_update(of=("self",)).filter(
                pk=invitation_stub["business_id"]
            ).first()
            invitation = Invitation.objects.select_for_update(of=("self",)).filter(
                pk=invitation_id, invited_user_id=user_id
            ).first()
            if invitation is None:
                raise InvitationUnavailable()
            if invitation.status != InvitationStatus.PENDING:
                raise InvitationConflict("Invitation is no longer pending.")
            if invitation.expires_at is None or invitation.expires_at <= timezone.now():
                invitation.status = InvitationStatus.EXPIRED
                expired = True
            else:
                invitation.status = InvitationStatus.DECLINED
            invitation.save(update_fields=("status", "updated_at"))
        if expired:
            raise InvitationConflict("Invitation has expired.")

    def revoke(
        self, *, actor_id: int, business_id: int, invitation_id: int, reason: str = ""
    ) -> None:
        with transaction.atomic():
            business = Business.objects.select_for_update(of=("self",)).filter(
                pk=business_id, is_active=True
            ).first()
            if business is None:
                raise InvitationUnavailable()
            self._require_employee_admin(actor_id=actor_id, business_id=business_id)
            invitation = Invitation.objects.select_for_update(of=("self",)).filter(
                pk=invitation_id, business_id=business_id
            ).first()
            if invitation is None:
                raise InvitationUnavailable()
            if invitation.status != InvitationStatus.PENDING:
                raise InvitationConflict("Only pending invitations can be revoked.")
            invitation.status = InvitationStatus.REVOKED
            invitation.revoked_by_id = actor_id
            invitation.revoked_at = timezone.now()
            invitation.revocation_reason = reason.strip()
            invitation.save(update_fields=(
                "status", "revoked_by", "revoked_at", "revocation_reason", "updated_at"
            ))
