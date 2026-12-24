from datetime import timedelta

from django.test import TestCase
from django.utils import timezone

from accounts.application.invitation_lifecycle import (
    InvitationAccessDenied,
    InvitationConflict,
    InvitationLifecycle,
    InvitationUnavailable,
)
from accounts.enums import InvitationStatus, RoleCode
from accounts.models import Business, Invitation, Membership, Permission, Role, RolePermission, User
from core.enums import PermissionCode


class InvitationLifecycleTests(TestCase):
    def setUp(self):
        self.owner = User.objects.create_user(
            email="owner@example.test", password="test-password", name="Owner", number="981001"
        )
        self.invitee = User.objects.create_user(
            email="invitee@example.test", password="test-password", name="Invitee", number="981002"
        )
        self.other_user = User.objects.create_user(
            email="other@example.test", password="test-password", name="Other", number="981003"
        )
        self.business = Business.objects.create(
            name="Invitation Test", slug="invitation-test"
        )
        self.owner_role = Role.objects.create(
            business=self.business, name="Owner", code=RoleCode.OWNER, is_system=True
        )
        self.manager_role = Role.objects.create(
            business=self.business, name="Manager", code=RoleCode.MANAGER, is_system=True
        )
        self.member_role = Role.objects.create(
            business=self.business, name="Cashier", code=RoleCode.CASHIER, is_system=True
        )
        Membership.objects.create(
            user=self.owner, business=self.business, role=self.owner_role, is_active=True
        )
        permission = Permission.objects.create(
            name="Create Employees", code=PermissionCode.EMPLOYEES_CREATE
        )
        RolePermission.objects.create(role=self.owner_role, permission=permission)
        RolePermission.objects.create(role=self.manager_role, permission=permission)
        Membership.objects.create(
            user=self.other_user, business=self.business, role=self.manager_role, is_active=True
        )
        self.service = InvitationLifecycle()

    def create_invitation(self, *, user=None, expires_at=None):
        return Invitation.objects.create(
            business=self.business,
            invited_user=user or self.invitee,
            email=(user or self.invitee).email,
            role=self.member_role,
            invited_by=self.owner,
            expires_at=expires_at or timezone.now() + timedelta(days=3),
            status=InvitationStatus.PENDING,
        )

    def test_create_targets_existing_account_and_list_is_recipient_scoped(self):
        invitation = self.service.create(
            actor_id=self.owner.pk,
            business_id=self.business.pk,
            email=self.invitee.email,
            role_id=self.member_role.pk,
        )
        self.assertEqual(invitation.invited_user_id, self.invitee.pk)
        self.assertEqual(invitation.email, self.invitee.email)
        self.assertEqual(
            [item.pk for item in self.service.list_my_pending(user_id=self.invitee.pk)],
            [invitation.pk],
        )
        self.assertEqual(self.service.list_my_pending(user_id=self.other_user.pk), ())

    def test_create_rejects_unknown_account_without_account_enumeration_detail(self):
        with self.assertRaises(InvitationUnavailable):
            self.service.create(
                actor_id=self.owner.pk,
                business_id=self.business.pk,
                email="missing@example.test",
                role_id=self.member_role.pk,
            )

    def test_create_requires_owner_even_if_manager_has_employee_permission(self):
        with self.assertRaises(InvitationAccessDenied):
            self.service.create(
                actor_id=self.other_user.pk,
                business_id=self.business.pk,
                email=self.invitee.email,
                role_id=self.member_role.pk,
            )

    def test_create_requires_employee_permission_and_valid_tenant(self):
        with self.assertRaises(InvitationAccessDenied):
            self.service.create(
                actor_id=self.invitee.pk,
                business_id=self.business.pk,
                email=self.other_user.email,
                role_id=self.member_role.pk,
            )
        with self.assertRaises(InvitationUnavailable):
            self.service.create(
                actor_id=self.owner.pk,
                business_id=self.business.pk + 1000,
                email=self.invitee.email,
                role_id=self.member_role.pk,
            )

    def test_accept_requires_recipient_and_creates_membership_atomically(self):
        invitation = self.create_invitation()
        with self.assertRaises(InvitationUnavailable):
            self.service.accept(user_id=self.other_user.pk, invitation_id=invitation.pk)

        membership_id = self.service.accept(
            user_id=self.invitee.pk, invitation_id=invitation.pk
        )
        membership = Membership.objects.get(pk=membership_id)
        invitation.refresh_from_db()
        self.assertEqual(membership.user_id, self.invitee.pk)
        self.assertEqual(membership.business_id, self.business.pk)
        self.assertEqual(membership.role_id, self.member_role.pk)
        self.assertEqual(invitation.status, InvitationStatus.ACCEPTED)
        self.assertEqual(invitation.accepted_by_id, self.invitee.pk)

    def test_accept_reactivates_existing_inactive_membership(self):
        membership = Membership.objects.create(
            user=self.invitee, business=self.business, role=self.owner_role, is_active=False
        )
        invitation = self.create_invitation()
        returned_id = self.service.accept(
            user_id=self.invitee.pk, invitation_id=invitation.pk
        )
        membership.refresh_from_db()
        self.assertEqual(returned_id, membership.pk)
        self.assertTrue(membership.is_active)
        self.assertEqual(membership.role_id, self.member_role.pk)

    def test_expired_invitation_is_marked_expired(self):
        invitation = self.create_invitation(
            expires_at=timezone.now() - timedelta(seconds=1)
        )
        with self.assertRaises(InvitationConflict):
            self.service.accept(user_id=self.invitee.pk, invitation_id=invitation.pk)
        invitation.refresh_from_db()
        self.assertEqual(invitation.status, InvitationStatus.EXPIRED)

    def test_decline_is_recipient_only_and_transitions_pending(self):
        invitation = self.create_invitation()
        with self.assertRaises(InvitationUnavailable):
            self.service.decline(user_id=self.other_user.pk, invitation_id=invitation.pk)
        self.service.decline(user_id=self.invitee.pk, invitation_id=invitation.pk)
        invitation.refresh_from_db()
        self.assertEqual(invitation.status, InvitationStatus.DECLINED)

    def test_revoke_requires_business_permission_and_records_actor(self):
        invitation = self.create_invitation()
        with self.assertRaises(InvitationAccessDenied):
            self.service.revoke(
                actor_id=self.invitee.pk,
                business_id=self.business.pk,
                invitation_id=invitation.pk,
            )
        self.service.revoke(
            actor_id=self.owner.pk,
            business_id=self.business.pk,
            invitation_id=invitation.pk,
            reason="Changed staffing plan",
        )
        invitation.refresh_from_db()
        self.assertEqual(invitation.status, InvitationStatus.REVOKED)
        self.assertEqual(invitation.revoked_by_id, self.owner.pk)
        self.assertEqual(invitation.revocation_reason, "Changed staffing plan")

    def test_expired_pending_invitation_does_not_block_reinvitation(self):
        old = self.create_invitation(
            expires_at=timezone.now() - timedelta(seconds=1)
        )
        new = self.service.create(
            actor_id=self.owner.pk,
            business_id=self.business.pk,
            email=self.invitee.email,
            role_id=self.member_role.pk,
        )
        old.refresh_from_db()
        self.assertEqual(old.status, InvitationStatus.EXPIRED)
        self.assertEqual(new.status, InvitationStatus.PENDING)

    def test_closed_invitation_does_not_block_a_new_invitation(self):
        old = self.create_invitation()
        self.service.decline(user_id=self.invitee.pk, invitation_id=old.pk)
        new = self.service.create(
            actor_id=self.owner.pk,
            business_id=self.business.pk,
            email=self.invitee.email,
            role_id=self.member_role.pk,
        )
        self.assertNotEqual(old.pk, new.pk)
        self.assertEqual(new.status, InvitationStatus.PENDING)


    def test_pending_invitation_inbox_is_bounded_and_paginates_beyond_1000(self):
        now = timezone.now()
        businesses = Business.objects.bulk_create([
            Business(name=f"Invitation Inbox {index}", slug=f"invitation-inbox-{index}")
            for index in range(1001)
        ])
        roles = Role.objects.bulk_create([
            Role(
                business=business,
                name="Cashier",
                code=RoleCode.CASHIER,
                is_system=True,
            )
            for business in businesses
        ])
        Invitation.objects.bulk_create([
            Invitation(
                business=business,
                invited_user=self.invitee,
                email=self.invitee.email,
                role=role,
                invited_by=self.owner,
                expires_at=now + timedelta(days=3),
                status=InvitationStatus.PENDING,
            )
            for business, role in zip(businesses, roles)
        ])

        first_page, first_has_more = self.service.list_my_pending_page(
            user_id=self.invitee.pk, page=1, page_size=100
        )
        self.assertEqual(len(first_page), 100)
        self.assertTrue(first_has_more)

        final_page, final_has_more = self.service.list_my_pending_page(
            user_id=self.invitee.pk, page=11, page_size=100
        )
        self.assertEqual(len(final_page), 1)
        self.assertFalse(final_has_more)

    def test_pending_invitation_pagination_rejects_invalid_bounds(self):
        for page, page_size in ((0, 50), (True, 50), (1, 0), (1, 101), (1, True)):
            with self.subTest(page=page, page_size=page_size):
                with self.assertRaises(ValueError):
                    self.service.list_my_pending_page(
                        user_id=self.invitee.pk, page=page, page_size=page_size
                    )
