from django.test import TestCase

from accounts.enums import RoleCode
from accounts.infrastructure.django.invitable_role_read_repository import (
    DjangoInvitableRoleReadRepository,
)
from accounts.models import Business, Role


class DjangoInvitableRoleReadRepositoryTests(TestCase):
    def setUp(self):
        self.business = Business.objects.create(
            name="Role Lookup Cafe",
            slug="role-lookup-cafe",
            number="role-lookup-1",
        )
        self.other_business = Business.objects.create(
            name="Other Role Cafe",
            slug="other-role-cafe",
            number="role-lookup-2",
        )

    def test_lists_only_roles_for_business_and_never_owner(self):
        cashier = Role.objects.create(
            business=self.business, name="Cashier", code=RoleCode.CASHIER,
            is_system=True,
        )
        Role.objects.create(
            business=self.business, name="Owner", code=RoleCode.OWNER,
            is_system=True,
        )
        Role.objects.create(
            business=self.other_business, name="Other Cashier",
            code=RoleCode.CASHIER, is_system=True,
        )

        rows = DjangoInvitableRoleReadRepository().list_invitable_roles(
            business_id=self.business.pk, limit=101, offset=0
        )

        self.assertEqual(
            [(row.role_id, row.name, row.code) for row in rows],
            [(cashier.pk, "Cashier", RoleCode.CASHIER)],
        )

    def test_empty_business_returns_empty_tuple(self):
        self.assertEqual(
            DjangoInvitableRoleReadRepository().list_invitable_roles(
                business_id=self.business.pk, limit=101, offset=0
            ),
            (),
        )

    def test_repository_respects_offset_and_limit(self):
        for index in range(5):
            Role.objects.create(
                business=self.business,
                name=f"Role {index}",
                code=f"ROLE_{index}",
            )
        rows = DjangoInvitableRoleReadRepository().list_invitable_roles(
            business_id=self.business.pk, limit=2, offset=2
        )
        self.assertEqual([row.name for row in rows], ["Role 2", "Role 3"])
