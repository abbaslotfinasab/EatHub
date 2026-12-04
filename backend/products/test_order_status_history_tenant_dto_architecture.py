from pathlib import Path

from django.test import SimpleTestCase

from accounts.views import ExplicitApplicationTenantAPIView
from products.presentation.order_status_history_read_views import (
    OrderStatusHistoryAPIView,
)
from products.urls import urlpatterns


class OrderStatusHistoryTenantDtoArchitectureTests(SimpleTestCase):
    def test_status_history_view_uses_application_tenant_base(self):
        self.assertTrue(
            issubclass(OrderStatusHistoryAPIView, ExplicitApplicationTenantAPIView)
        )

    def test_status_history_presentation_has_no_legacy_tenant_model_access(self):
        source = Path(__file__).parent.joinpath(
            "presentation", "order_status_history_read_views.py"
        ).read_text(encoding="utf-8")
        self.assertNotRegex(source, r"request\.(business|membership|role)\b")

    def test_existing_status_history_route_resolves_to_dto_view(self):
        route_views = {
            pattern.name: getattr(pattern.callback, "cls", None)
            for pattern in urlpatterns
        }
        self.assertIs(route_views["order-status-history"], OrderStatusHistoryAPIView)

    def test_status_history_presentation_uses_application_query_without_orm_access(self):
        source = Path(__file__).parent.joinpath(
            "presentation", "order_status_history_read_views.py"
        ).read_text(encoding="utf-8")
        self.assertIn("get_order_status_history", source)
        self.assertNotIn("products.infrastructure", source)
        self.assertNotIn("products.models", source)

    def test_status_history_application_boundary_has_no_framework_or_infrastructure_imports(self):
        application = Path(__file__).parent / "application"
        source = (
            (application / "get_order_status_history.py").read_text(encoding="utf-8")
            + (application / "ports" / "order_status_history_read_repository.py").read_text(encoding="utf-8")
            + (application / "order_status_history_read.py").read_text(encoding="utf-8")
        )
        self.assertNotRegex(
            source,
            r"django|rest_framework|infrastructure|products\\.models",
        )
