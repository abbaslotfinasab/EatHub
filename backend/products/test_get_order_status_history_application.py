from unittest.mock import Mock

from django.test import SimpleTestCase

from products.application.get_order_status_history import GetOrderStatusHistory
from products.application.order_status_history_read import OrderStatusHistoryResult


class GetOrderStatusHistoryTests(SimpleTestCase):
    def test_query_delegates_scalar_tenant_and_order_ids_to_port(self):
        result = OrderStatusHistoryResult(order_id=7, history=())
        repository = Mock()
        repository.list_for_order.return_value = result

        actual = GetOrderStatusHistory(repository).execute(
            business_id=42,
            order_id=7,
        )

        repository.list_for_order.assert_called_once_with(42, 7)
        self.assertIs(actual, result)

    def test_query_returns_none_when_order_is_not_visible_to_business(self):
        repository = Mock()
        repository.list_for_order.return_value = None

        actual = GetOrderStatusHistory(repository).execute(
            business_id=99,
            order_id=7,
        )

        self.assertIsNone(actual)
