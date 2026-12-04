from pathlib import Path

from django.test import SimpleTestCase

from accounts.views import ExplicitApplicationTenantAPIView
from products.presentation.order_payment_event_read_views import (
    OrderPaymentEventListAPIView,
)
from products.urls import urlpatterns


class OrderPaymentEventReadTenantDtoArchitectureTests(SimpleTestCase):
    def test_payment_event_read_view_uses_application_tenant_base(self):
        self.assertTrue(
            issubclass(OrderPaymentEventListAPIView, ExplicitApplicationTenantAPIView)
        )

    def test_payment_event_read_presentation_has_no_legacy_tenant_model_access(self):
        source = Path(__file__).parent.joinpath(
            "presentation", "order_payment_event_read_views.py"
        ).read_text(encoding="utf-8")
        self.assertNotRegex(source, r"request\.(business|membership|role)\b")

    def test_existing_payment_event_route_resolves_to_dto_view(self):
        route_views = {
            pattern.name: getattr(pattern.callback, "cls", None)
            for pattern in urlpatterns
        }
        self.assertIs(
            route_views["order-payment-events"],
            OrderPaymentEventListAPIView,
        )

    def test_payment_event_view_uses_application_query_without_orm_repository_import(self):
        source = Path(__file__).parent.joinpath(
            "presentation", "order_payment_event_read_views.py"
        ).read_text(encoding="utf-8")
        self.assertIn("get_order_payment_events", source)
        self.assertNotIn("infrastructure.django", source)
        self.assertNotIn("products.models", source)

    def test_payment_event_application_boundary_has_no_framework_or_infrastructure_imports(self):
        application = Path(__file__).parent / "application"
        source = (application / "get_order_payment_events.py").read_text(encoding="utf-8")
        port = (application / "ports" / "order_payment_event_read_repository.py").read_text(encoding="utf-8")
        dto = (application / "order_payment_event_read.py").read_text(encoding="utf-8")
        self.assertNotRegex(source + port + dto, r"django|rest_framework|infrastructure|products\.models")
