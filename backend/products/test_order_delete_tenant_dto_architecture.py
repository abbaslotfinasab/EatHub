from pathlib import Path

from django.test import SimpleTestCase

from accounts.views import ExplicitApplicationTenantAPIView
from products.presentation.order_delete_views import OrderDeleteAPIView
from products.urls import urlpatterns


class OrderDeleteTenantDtoArchitectureTests(SimpleTestCase):
    def test_delete_view_uses_application_tenant_base(self):
        self.assertTrue(
            issubclass(OrderDeleteAPIView, ExplicitApplicationTenantAPIView)
        )

    def test_delete_presentation_has_no_legacy_tenant_model_access(self):
        source = Path(__file__).parent.joinpath(
            "presentation", "order_delete_views.py"
        ).read_text(encoding="utf-8")
        self.assertNotRegex(source, r"request\.(business|membership|role)\b")
        self.assertIn("request.business_id", source)
        self.assertNotIn("DjangoOrderReadRepository", source)
        self.assertNotIn("OrderService", source)

    def test_existing_delete_route_resolves_to_dto_view(self):
        route_views = {
            pattern.name: getattr(pattern.callback, "cls", None)
            for pattern in urlpatterns
        }
        self.assertIs(route_views["order-delete"], OrderDeleteAPIView)
