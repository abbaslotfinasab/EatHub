from django.db.models.signals import pre_delete
from django.dispatch import receiver
from django.utils import timezone

from accounts.enums import InvitationStatus
from accounts.models import Invitation, User


@receiver(pre_delete, sender=User)
def expire_pending_invitations_for_deleted_recipient(sender, instance, using, **kwargs):
    """Keep invitation history while closing invitations whose recipient is deleted."""
    Invitation.objects.using(using).filter(
        invited_user_id=instance.pk,
        status=InvitationStatus.PENDING,
    ).update(
        status=InvitationStatus.EXPIRED,
        updated_at=timezone.now(),
    )
