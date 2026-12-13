from django.test import TestCase

from accounts.enums import InvitationStatus
from accounts.models import Business, Invitation, Role, User


class InvitationRecipientDeletionTests(TestCase):
    def test_deleting_recipient_preserves_invitation_history(self):
        owner = User.objects.create_user(
            email="owner-retention@example.test",
            password="test-password",
            name="Owner",
            number="982001",
        )
        recipient = User.objects.create_user(
            email="recipient-retention@example.test",
            password="test-password",
            name="Recipient",
            number="982002",
        )
        business = Business.objects.create(
            name="Invitation Retention",
            slug="invitation-retention",
        )
        role = Role.objects.create(
            business=business,
            name="Cashier",
            code="CASHIER",
            is_system=True,
        )
        invitation = Invitation.objects.create(
            business=business,
            invited_user=recipient,
            email=recipient.email,
            role=role,
            invited_by=owner,
            status=InvitationStatus.PENDING,
        )

        recipient.delete()

        invitation.refresh_from_db()
        self.assertIsNone(invitation.invited_user_id)
        self.assertEqual(invitation.email, "recipient-retention@example.test")
        self.assertEqual(invitation.status, InvitationStatus.EXPIRED)
        self.assertTrue(Invitation.objects.filter(pk=invitation.pk).exists())
