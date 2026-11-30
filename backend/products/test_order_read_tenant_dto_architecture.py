from pathlib import Path

from django.test import SimpleTestCase

from accounts.views import ExplicitApplicationTenantAPIView
from products.presentation.order_read_views import (
    OrderDetailAPIView,
    OrderListAPIView,
)
from products.urls import urlpatterns


class OrderReadTenantDtoArchitectureTests(SimpleTestCase):
    def test_order_read_views_use_application_tenant_base(self):
        for view in (OrderListAPIView, OrderDetailAPIView):
            with self.subTest(view=view.__name__):
                self.assertTrue(issubclass(view, ExplicitApplicationTenantAPIView))

    def test_order_read_presentation_has_no_legacy_tenant_model_access(self):
        source = Path(__file__).parent.joinpath(
            "presentation", "order_read_views.py"
        ).read_text(encoding="utf-8")
        self.assertNotRegex(source, r"request\\.(business|membership|role)\\b")

    def test_existing_order_read_routes_resolve_to_dto_views(self):
        route_views = {
            pattern.name: getattr(pattern.callback, "cls", None)
            for pattern in urlpatterns
        }
        self.assertIs(route_views["order-list"], OrderListAPIView)
        self.assertIs(route_views["order-detail"], OrderDetailAPIView)
