from inspect import signature
from pathlib import Path
from unittest.mock import patch

from django.test import SimpleTestCase

from accounts.views import ExplicitApplicationTenantAPIView
from products.application.create_order_refund import CreateOrderRefund
from products.presentation.order_refund_views import OrderRefundAPIView
from products.services.order_service import OrderService
from products.urls import urlpatterns


class OrderRefundTenantDtoArchitectureTests(SimpleTestCase):
    def test_refund_view_uses_application_tenant_base(self):
        self.assertTrue(
            issubclass(OrderRefundAPIView, ExplicitApplicationTenantAPIView)
        )

    def test_refund_presentation_uses_only_scalar_tenant_context(self):
        source = Path(__file__).parent.joinpath(
            "presentation", "order_refund_views.py"
        ).read_text(encoding="utf-8")
        self.assertNotRegex(source, r"request\.(business|membership|role)\b")
        self.assertIn("request.role_code", source)
        self.assertIn("request.business_id", source)

    def test_existing_refund_route_resolves_to_dto_view(self):
        route_views = {
            pattern.name: getattr(pattern.callback, "cls", None)
            for pattern in urlpatterns
        }
        self.assertIs(route_views["order-refund"], OrderRefundAPIView)

    def test_application_use_case_accepts_scalar_business_id(self):
        parameters = signature(CreateOrderRefund.execute).parameters
        self.assertIn("business_id", parameters)
        self.assertNotIn("business", parameters)

    @patch.object(OrderService, "refund_order")
    @patch("products.application.create_order_refund.Business.objects.get")
    def test_use_case_resolves_business_and_preserves_service_contract(
        self, get_business, refund_order
    ):
        business = object()
        user = object()
        get_business.return_value = business
        refund_order.return_value = object()

        result = CreateOrderRefund().execute(
            business_id=42,
            order_id=7,
            user=user,
            idempotency_key="key",
            reason="Customer requested refund",
            reference="ref-1",
            amount=None,
            confirm_external_refund=False,
        )

        get_business.assert_called_once_with(pk=42)
        refund_order.assert_called_once_with(
            business=business,
            order_id=7,
            user=user,
            idempotency_key="key",
            reason="Customer requested refund",
            reference="ref-1",
            amount=None,
            confirm_external_refund=False,
        )
        self.assertIs(result, refund_order.return_value)
