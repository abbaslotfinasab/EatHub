from unittest.mock import Mock

from django.test import SimpleTestCase

from products.application.get_order_payment_events import GetOrderPaymentEvents
from products.application.order_payment_event_read import OrderPaymentEventsResult


class GetOrderPaymentEventsTests(SimpleTestCase):
    def test_query_delegates_scalar_tenant_and_order_ids_to_port(self):
        result = OrderPaymentEventsResult(order_id=7, events=())
        repository = Mock()
        repository.list_for_order.return_value = result

        actual = GetOrderPaymentEvents(repository).execute(
            business_id=42,
            order_id=7,
        )

        repository.list_for_order.assert_called_once_with(42, 7)
        self.assertIs(actual, result)

    def test_query_returns_none_when_order_is_not_visible_to_business(self):
        repository = Mock()
        repository.list_for_order.return_value = None

        actual = GetOrderPaymentEvents(repository).execute(
            business_id=99,
            order_id=7,
        )

        self.assertIsNone(actual)
