from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock

from accounts.application.list_invitable_roles import (
    InvitableRolesAccessDenied,
    ListInvitableRoles,
)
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

        result = self.service.execute(actor_id=7, business_id=12)

        self.assertEqual(result, expected)
        self.tenant_resolver.resolve.assert_called_once_with(user_id=7, business_id=12)
        self.repository.list_invitable_roles.assert_called_once_with(business_id=12)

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
