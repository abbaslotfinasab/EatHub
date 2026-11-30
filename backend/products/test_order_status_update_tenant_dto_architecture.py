from inspect import signature
from pathlib import Path
from unittest.mock import patch

from django.test import SimpleTestCase

from accounts.views import ExplicitApplicationTenantAPIView
from products.application.update_order_status import UpdateOrderStatus
from products.presentation.order_status_update_views import OrderStatusUpdateAPIView
from products.services.order_service import OrderService
from products.urls import urlpatterns


class OrderStatusUpdateTenantDtoArchitectureTests(SimpleTestCase):
    def test_status_update_view_uses_application_tenant_base(self):
        self.assertTrue(
            issubclass(OrderStatusUpdateAPIView, ExplicitApplicationTenantAPIView)
        )

    def test_status_update_presentation_has_no_legacy_tenant_model_access(self):
        source = Path(__file__).parent.joinpath(
            "presentation", "order_status_update_views.py"
        ).read_text(encoding="utf-8")
        self.assertNotRegex(source, r"request\.(business|membership|role)\b")
        self.assertIn("request.role_code", source)
        self.assertIn("request.business_id", source)

    def test_existing_status_update_route_resolves_to_dto_view(self):
        route_views = {
            pattern.name: getattr(pattern.callback, "cls", None)
            for pattern in urlpatterns
        }
        self.assertIs(route_views["order-status-update"], OrderStatusUpdateAPIView)

    def test_application_use_case_accepts_scalar_business_id(self):
        parameters = signature(UpdateOrderStatus.execute).parameters
        self.assertIn("business_id", parameters)
        self.assertNotIn("business", parameters)

    @patch.object(OrderService, "update_status")
    @patch("products.application.update_order_status.Business.objects.get")
    def test_use_case_resolves_business_in_application_boundary(
        self, get_business, update_status
    ):
        business = object()
        user = object()
        get_business.return_value = business
        update_status.return_value = object()

        result = UpdateOrderStatus().execute(
            business_id=42,
            order_id=7,
            user=user,
            status="confirmed",
        )

        get_business.assert_called_once_with(pk=42)
        update_status.assert_called_once_with(
            business=business,
            order_id=7,
            status="confirmed",
            payment_status=None,
            payment_method=None,
            user=user,
        )
        self.assertIs(result, update_status.return_value)
