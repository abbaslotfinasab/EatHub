from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock

from accounts.application.list_invitable_roles import (
    InvitableRolesAccessDenied,
    ListInvitableRoles,
)
from accounts.application.tenant_context import BusinessAccessDeniedError
from core.enums import PermissionCode


class ListInvitableRolesTests(TestCase):
    def setUp(self):
        self.tenant_resolver = Mock()
        self.repository = Mock()
        self.service = ListInvitableRoles(
            tenant_context_resolver=self.tenant_resolver,
            repository=self.repository,
        )

    def test_owner_with_employee_create_permission_can_list_business_roles(self):
        self.tenant_resolver.resolve.return_value = SimpleNamespace(
            business_id=12,
            role_code="OWNER",
            permissions=(PermissionCode.EMPLOYEES_CREATE.value,),
        )
        expected = (SimpleNamespace(role_id=3, name="Cashier", code="CASHIER"),)
        self.repository.list_invitable_roles.return_value = expected

        result, has_more = self.service.execute(
            actor_id=7, business_id=12, page=1, page_size=50
        )

        self.assertEqual(result, expected)
        self.assertFalse(has_more)
        self.tenant_resolver.resolve.assert_called_once_with(user_id=7, business_id=12)
        self.repository.list_invitable_roles.assert_called_once_with(
            business_id=12, limit=51, offset=0
        )

    def test_non_owner_cannot_list_invitable_roles(self):
        self.tenant_resolver.resolve.return_value = SimpleNamespace(
            business_id=12,
            role_code="MANAGER",
            permissions=(PermissionCode.EMPLOYEES_CREATE.value,),
        )
        with self.assertRaises(InvitableRolesAccessDenied):
            self.service.execute(actor_id=7, business_id=12)
        self.repository.list_invitable_roles.assert_not_called()

    def test_owner_without_employee_create_permission_is_denied(self):
        self.tenant_resolver.resolve.return_value = SimpleNamespace(
            business_id=12,
            role_code="OWNER",
            permissions=(),
        )
        with self.assertRaises(InvitableRolesAccessDenied):
            self.service.execute(actor_id=7, business_id=12)
        self.repository.list_invitable_roles.assert_not_called()

    def test_inactive_or_unrelated_membership_is_denied(self):
        self.tenant_resolver.resolve.side_effect = BusinessAccessDeniedError()
        with self.assertRaises(InvitableRolesAccessDenied):
            self.service.execute(actor_id=7, business_id=12)
        self.repository.list_invitable_roles.assert_not_called()

    def test_invalid_pagination_is_rejected(self):
        for page, page_size in ((0, 10), (1, 101), (True, 10), (1, False)):
            with self.subTest(page=page, page_size=page_size):
                with self.assertRaises(ValueError):
                    self.service.execute(
                        actor_id=7, business_id=12, page=page, page_size=page_size
                    )
