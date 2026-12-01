from inspect import signature
from pathlib import Path
from unittest.mock import patch

from django.test import SimpleTestCase

from accounts.views import ExplicitApplicationTenantAPIView
from products.application.create_order import CreateOrder
from products.presentation.order_status_update_views import OrderStatusUpdateAPIView
from products.services.order_service import OrderService
from products.views import OrderCreateAPIView
from products.urls import urlpatterns


class OrderCreateTenantDtoArchitectureTests(SimpleTestCase):
    def test_order_create_view_uses_application_tenant_base(self):
        self.assertTrue(
            issubclass(OrderCreateAPIView, ExplicitApplicationTenantAPIView)
        )

    def test_order_create_presentation_uses_scalar_tenant_context(self):
        source = Path(__file__).parent.joinpath("views.py").read_text(
            encoding="utf-8"
        )
        start = source.index("class OrderCreateAPIView(")
        end = source.index("\n\nclass OrderListAPIView(", start)
        view_source = source[start:end]

        self.assertIn("request.business_id", view_source)
        self.assertNotRegex(
            view_source,
            r"request\\.(business|membership|role)\\b",
        )

    def test_create_order_use_case_accepts_business_id_not_business(self):
        parameters = signature(CreateOrder.execute).parameters
        self.assertIn("business_id", parameters)
        self.assertNotIn("business", parameters)

    @patch.object(OrderService, "create_order")
    @patch("products.application.create_order.Business.objects.get")
    def test_use_case_resolves_business_at_application_boundary(
        self, get_business, create_order
    ):
        business = object()
        payload = {"items": []}
        user = object()
        get_business.return_value = business
        create_order.return_value = object()

        result = CreateOrder().execute(
            business_id=42,
            validated_data=payload,
            user=user,
            idempotency_key="key",
        )

        get_business.assert_called_once_with(pk=42)
        create_order.assert_called_once_with(
            business=business,
            validated_data=payload,
            user=user,
            idempotency_key="key",
        )
        self.assertIs(result, create_order.return_value)

    def test_existing_order_create_route_resolves_to_migrated_view(self):
        route_views = {
            pattern.name: getattr(pattern.callback, "cls", None)
            for pattern in urlpatterns
        }
        self.assertIs(route_views["order-create"], OrderCreateAPIView)
