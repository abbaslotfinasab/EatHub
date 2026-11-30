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
        self.assertNotRegex(source, r"request\\.(business|membership|role)\\b")

    def test_existing_payment_event_route_resolves_to_dto_view(self):
        route_views = {
            pattern.name: getattr(pattern.callback, "cls", None)
            for pattern in urlpatterns
        }
        self.assertIs(
            route_views["order-payment-events"],
            OrderPaymentEventListAPIView,
        )
