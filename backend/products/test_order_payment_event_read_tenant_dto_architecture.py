import re
from pathlib import Path

from django.test import SimpleTestCase
from django.urls import resolve

from accounts.views import ExplicitApplicationTenantAPIView
from products.presentation.order_payment_event_read_views import (
    OrderPaymentEventListAPIView,
)


class OrderPaymentEventReadTenantDtoArchitectureTests(SimpleTestCase):
    def test_view_uses_dto_only_tenant_base(self):
        self.assertTrue(
            issubclass(OrderPaymentEventListAPIView, ExplicitApplicationTenantAPIView)
        )

    def test_view_does_not_access_legacy_request_tenant_models(self):
        source = Path(
            "products/presentation/order_payment_event_read_views.py"
        ).read_text()
        self.assertIsNone(
            re.search(r"request\.(business|membership|role)\b", source)
        )

    def test_existing_payment_event_route_uses_dto_view(self):
        match = resolve("/api/products/orders/123/payment-events/")
        self.assertEqual(match.url_name, "order-payment-events")
        self.assertIs(match.func.view_class, OrderPaymentEventListAPIView)
