from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock

from accounts.application.list_invitable_roles import InvitableRolesAccessDenied, ListInvitableRoles
from accounts.application.tenant_context import BusinessAccessDeniedError
from core.enums import PermissionCode


class ListInvitableRolesTests(TestCase):
    def setUp(self):
        self.resolver = Mock()
        self.repository = Mock()
        self.repository.is_business_owner_role.return_value = True
        self.service = ListInvitableRoles(tenant_context_resolver=self.resolver, repository=self.repository)

    def test_owner_with_live_employee_create_permission_can_list_roles(self):
        self.resolver.resolve.return_value = SimpleNamespace(
            business_id=12, role_id=4, role_code="OWNER", permissions=(PermissionCode.EMPLOYEES_CREATE.value,),
        )
        rows = (SimpleNamespace(role_id=3, name="Cashier", code="CASHIER"),)
        self.repository.list_invitable_roles.return_value = rows
        actual, has_more = self.service.execute(actor_id=7, business_id=12, page=2, page_size=10)
        self.assertEqual(actual, rows)
        self.assertFalse(has_more)
        self.resolver.resolve.assert_called_once_with(user_id=7, business_id=12)
        self.repository.is_business_owner_role.assert_called_once_with(role_id=4, business_id=12)
        self.repository.list_invitable_roles.assert_called_once_with(business_id=12, limit=11, offset=10)

    def test_non_owner_is_denied_even_with_permission(self):
        self.resolver.resolve.return_value = SimpleNamespace(
            business_id=12, role_id=4, role_code="MANAGER", permissions=(PermissionCode.EMPLOYEES_CREATE.value,),
        )
        with self.assertRaises(InvitableRolesAccessDenied):
            self.service.execute(actor_id=7, business_id=12)
        self.repository.is_business_owner_role.assert_not_called()
        self.repository.list_invitable_roles.assert_not_called()

    def test_owner_without_live_permission_is_denied(self):
        self.resolver.resolve.return_value = SimpleNamespace(business_id=12, role_id=4, role_code="OWNER", permissions=())
        with self.assertRaises(InvitableRolesAccessDenied):
            self.service.execute(actor_id=7, business_id=12)
        self.repository.is_business_owner_role.assert_not_called()
        self.repository.list_invitable_roles.assert_not_called()

    def test_global_owner_role_is_denied(self):
        self.resolver.resolve.return_value = SimpleNamespace(
            business_id=12, role_id=4, role_code="OWNER", permissions=(PermissionCode.EMPLOYEES_CREATE.value,),
        )
        self.repository.is_business_owner_role.return_value = False
        with self.assertRaises(InvitableRolesAccessDenied):
            self.service.execute(actor_id=7, business_id=12)
        self.repository.list_invitable_roles.assert_not_called()

    def test_inactive_or_unrelated_membership_is_denied(self):
        self.resolver.resolve.side_effect = BusinessAccessDeniedError()
        with self.assertRaises(InvitableRolesAccessDenied):
            self.service.execute(actor_id=7, business_id=12)
        self.repository.list_invitable_roles.assert_not_called()

    def test_boolean_and_out_of_range_pagination_is_rejected(self):
        for page, page_size in ((True, 10), (0, 10), (1, False), (1, 101)):
            with self.subTest(page=page, page_size=page_size), self.assertRaises(ValueError):
                self.service.execute(actor_id=7, business_id=12, page=page, page_size=page_size)
