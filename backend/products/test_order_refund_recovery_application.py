from unittest.mock import Mock

from django.test import SimpleTestCase

from products.application.get_order_refund_recovery import GetOrderRefundRecovery
from products.application.order_refund_recovery import OrderRefundRecoveryResult


class OrderRefundRecoveryApplicationTests(SimpleTestCase):
    def test_query_delegates_scalar_tenant_and_order_ids_to_port(self):
        result = OrderRefundRecoveryResult(
            order_id=7,
            payment_status="refunded",
            refunds=(),
        )
        repository = Mock()
        repository.get_recovery_state_for_business.return_value = result

        actual = GetOrderRefundRecovery(repository).execute(
            business_id=42,
            order_id=7,
        )

        repository.get_recovery_state_for_business.assert_called_once_with(42, 7)
        self.assertIs(actual, result)

    def test_query_returns_none_when_order_is_not_visible_to_business(self):
        repository = Mock()
        repository.get_recovery_state_for_business.return_value = None

        actual = GetOrderRefundRecovery(repository).execute(
            business_id=99,
            order_id=7,
        )

        self.assertIsNone(actual)
