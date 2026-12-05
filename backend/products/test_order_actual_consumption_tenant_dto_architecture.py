from pathlib import Path

from django.test import SimpleTestCase

from accounts.views import ExplicitApplicationTenantAPIView
from products.presentation.order_actual_consumption_views import OrderActualConsumptionAPIView
from products.urls import urlpatterns


class OrderActualConsumptionTenantDtoArchitectureTests(SimpleTestCase):
    def test_consumption_view_uses_application_tenant_base(self):
        self.assertTrue(
            issubclass(OrderActualConsumptionAPIView, ExplicitApplicationTenantAPIView)
        )

    def test_consumption_presentation_has_no_legacy_tenant_model_access(self):
        source = Path(__file__).parent.joinpath(
            "presentation", "order_actual_consumption_views.py"
        ).read_text(encoding="utf-8")
        self.assertNotRegex(source, r"request\\.(business|membership|role)\\b")
        self.assertIn("request.business_id", source)
        self.assertNotIn("request.business.", source)
        self.assertIn("record_order_actual_consumption(", source)
        self.assertNotIn("OrderInventoryService.record_consumption", source)

    def test_consumption_get_uses_application_query_boundary(self):
        source = Path(__file__).parent.joinpath(
            "presentation", "order_actual_consumption_views.py"
        ).read_text(encoding="utf-8")
        self.assertIn("get_order_actual_consumption(", source)
        self.assertNotRegex(
            source,
            r"(^|\\n)\\s*(from|import) products\\.(infrastructure|services|models)",
        )

    def test_existing_consumption_route_resolves_to_dto_view(self):
        route_views = {
            pattern.name: getattr(pattern.callback, "cls", None)
            for pattern in urlpatterns
        }
        self.assertIs(
            route_views["order-actual-consumption"],
            OrderActualConsumptionAPIView,
        )
