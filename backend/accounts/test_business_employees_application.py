from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock

from accounts.application.list_business_employees import (
    BusinessEmployeesAccessDenied,
    ListBusinessEmployees,
)
from accounts.application.tenant_context import BusinessAccessDeniedError
from core.enums import PermissionCode


class ListBusinessEmployeesTests(TestCase):
    def setUp(self):
        self.resolver = Mock()
        self.repository = Mock()
        self.service = ListBusinessEmployees(
            tenant_context_resolver=self.resolver,
            repository=self.repository,
        )

    def test_member_with_live_view_permission_can_list_employees(self):
        self.resolver.resolve.return_value = SimpleNamespace(
            business_id=12,
            permissions=(PermissionCode.EMPLOYEES_VIEW.value,),
        )
        rows = (SimpleNamespace(
            membership_id=3, display_name="Sam", role_name="Cashier", role_code="CASHIER",
        ),)
        self.repository.list_active_business_employees.return_value = rows
        actual, has_more = self.service.execute(
            actor_id=7, business_id=12, page=2, page_size=10,
        )
        self.assertEqual(actual, rows)
        self.assertFalse(has_more)
        self.resolver.resolve.assert_called_once_with(user_id=7, business_id=12)
        self.repository.list_active_business_employees.assert_called_once_with(
            business_id=12, limit=11, offset=10,
        )

    def test_missing_permission_is_denied(self):
        self.resolver.resolve.return_value = SimpleNamespace(business_id=12, permissions=())
        with self.assertRaises(BusinessEmployeesAccessDenied):
            self.service.execute(actor_id=7, business_id=12)
        self.repository.list_active_business_employees.assert_not_called()

    def test_inactive_or_unrelated_membership_is_denied(self):
        self.resolver.resolve.side_effect = BusinessAccessDeniedError()
        with self.assertRaises(BusinessEmployeesAccessDenied):
            self.service.execute(actor_id=7, business_id=12)
        self.repository.list_active_business_employees.assert_not_called()

    def test_boolean_and_out_of_range_pagination_is_rejected(self):
        for page, page_size in ((True, 10), (0, 10), (1, False), (1, 101)):
            with self.subTest(page=page, page_size=page_size), self.assertRaises(ValueError):
                self.service.execute(
                    actor_id=7, business_id=12, page=page, page_size=page_size,
                )
