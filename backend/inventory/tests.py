from pathlib import Path

from django.test import SimpleTestCase

from accounts.views import ExplicitApplicationTenantAPIView
from inventory.views import StockBalanceListAPIView


class StockBalanceTenantDtoArchitectureTests(SimpleTestCase):
    def test_stock_balance_view_uses_application_tenant_base(self):
        self.assertTrue(
            issubclass(StockBalanceListAPIView, ExplicitApplicationTenantAPIView)
        )

    def test_inventory_views_do_not_read_legacy_request_tenant_models(self):
        source = Path(__file__).with_name("views.py").read_text(encoding="utf-8")

        self.assertNotRegex(source, r"request\\.(business|membership|role)\\b")
