from django.test import TestCase

from accounts.enums import RoleCode
from accounts.infrastructure.django.invitable_role_read_repository import DjangoInvitableRoleReadRepository
from accounts.models import Business, Role


class DjangoInvitableRoleReadRepositoryTests(TestCase):
    def setUp(self):
        self.business = Business.objects.create(name="Invitable Roles Cafe", slug="invitable-roles-cafe", number="invitable-1")
        self.other = Business.objects.create(name="Other Roles Cafe", slug="other-roles-cafe", number="invitable-2")

    def test_business_owner_role_requires_exact_business(self):
        owner = Role.objects.create(business=self.business, name="Owner", code=RoleCode.OWNER, is_system=True)
        global_owner = Role.objects.create(business=None, name="Global Owner", code=RoleCode.OWNER, is_system=True)
        repository = DjangoInvitableRoleReadRepository()
        self.assertTrue(repository.is_business_owner_role(role_id=owner.pk, business_id=self.business.pk))
        self.assertFalse(repository.is_business_owner_role(role_id=global_owner.pk, business_id=self.business.pk))
        self.assertFalse(repository.is_business_owner_role(role_id=owner.pk, business_id=self.other.pk))

    def test_filters_to_business_and_excludes_owner(self):
        cashier = Role.objects.create(business=self.business, name="Cashier", code=RoleCode.CASHIER, is_system=True)
        Role.objects.create(business=self.business, name="Owner", code=RoleCode.OWNER, is_system=True)
        Role.objects.create(business=self.other, name="Other Cashier", code=RoleCode.CASHIER, is_system=True)
        rows = DjangoInvitableRoleReadRepository().list_invitable_roles(business_id=self.business.pk, limit=100, offset=0)
        self.assertEqual([(r.role_id, r.name, r.code) for r in rows], [(cashier.pk, "Cashier", RoleCode.CASHIER)])

    def test_deterministic_offset_and_limit(self):
        for i in range(5):
            Role.objects.create(business=self.business, name=f"Role {i}", code=f"ROLE_{i}")
        rows = DjangoInvitableRoleReadRepository().list_invitable_roles(business_id=self.business.pk, limit=2, offset=2)
        self.assertEqual([r.name for r in rows], ["Role 2", "Role 3"])

    def test_invalid_bounds_are_rejected(self):
        for limit, offset in ((0, 0), (1, -1), (True, 0)):
            with self.subTest(limit=limit, offset=offset), self.assertRaises(ValueError):
                DjangoInvitableRoleReadRepository().list_invitable_roles(business_id=self.business.pk, limit=limit, offset=offset)
