from inspect import signature
from pathlib import Path
from unittest.mock import patch

from django.test import SimpleTestCase

from accounts.views import ExplicitApplicationTenantAPIView
from products.application.update_order import UpdateOrder
from products.presentation.order_update_views import OrderUpdateAPIView
from products.services.order_service import OrderService
from products.urls import urlpatterns


class OrderUpdateTenantDtoArchitectureTests(SimpleTestCase):
    def test_update_view_uses_application_tenant_base(self):
        self.assertTrue(
            issubclass(OrderUpdateAPIView, ExplicitApplicationTenantAPIView)
        )

    def test_update_presentation_has_no_legacy_tenant_model_access(self):
        source = Path(__file__).parent.joinpath(
            "presentation", "order_update_views.py"
        ).read_text(encoding="utf-8")
        self.assertNotRegex(source, r"request\\.(business|membership|role)\\b")
        self.assertIn("request.role_code", source)
        self.assertIn("request.business_id", source)

    def test_existing_update_route_resolves_to_dto_view(self):
        route_views = {
            pattern.name: getattr(pattern.callback, "cls", None)
            for pattern in urlpatterns
        }
        self.assertIs(route_views["order-update"], OrderUpdateAPIView)

    def test_application_use_case_accepts_scalar_business_id(self):
        parameters = signature(UpdateOrder.execute).parameters
        self.assertIn("business_id", parameters)
        self.assertNotIn("business", parameters)

    @patch.object(OrderService, "update_order")
    @patch("products.application.update_order.Business.objects.get")
    def test_use_case_resolves_business_in_application_boundary(
        self, get_business, update_order
    ):
        business = object()
        payload = {"notes": "updated"}
        user = object()
        get_business.return_value = business
        update_order.return_value = object()

        result = UpdateOrder().execute(
            business_id=42,
            order_id=7,
            validated_data=payload,
            user=user,
        )

        get_business.assert_called_once_with(pk=42)
        update_order.assert_called_once_with(
            business=business,
            order_id=7,
            validated_data=payload,
            user=user,
        )
        self.assertIs(result, update_order.return_value)
