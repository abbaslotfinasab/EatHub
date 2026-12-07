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

        self.assertNotRegex(source, r"request\.(business|membership|role)\b")


class InventoryOperationsTenantDtoArchitectureTests(SimpleTestCase):
    def test_inventory_operation_views_use_application_tenant_base(self):
        from inventory.presentation.operation_views import (
            IssueListCreateAPIView,
            IssueDetailAPIView,
            TransferListCreateAPIView,
            TransferDetailAPIView,
            StocktakeListCreateAPIView,
            StocktakeDetailAPIView,
            OpeningStockCreateAPIView,
            OpeningStockDetailAPIView,
            MovementHistoryAPIView,
        )

        views = (
            IssueListCreateAPIView,
            IssueDetailAPIView,
            TransferListCreateAPIView,
            TransferDetailAPIView,
            StocktakeListCreateAPIView,
            StocktakeDetailAPIView,
            OpeningStockCreateAPIView,
            OpeningStockDetailAPIView,
            MovementHistoryAPIView,
        )
        for view in views:
            with self.subTest(view=view.__name__):
                self.assertTrue(issubclass(view, ExplicitApplicationTenantAPIView))

    def test_inventory_operation_presentation_has_no_legacy_tenant_model_access(self):
        source = (
            Path(__file__).parent
            .joinpath("presentation", "operation_views.py")
            .read_text(encoding="utf-8")
        )
        self.assertNotRegex(source, r"request\.(business|membership|role)\b")



class InventoryMasterDataTenantDtoArchitectureTests(SimpleTestCase):
    def test_inventory_master_data_views_use_application_tenant_base(self):
        from inventory.presentation.master_data_views import (
            ItemListCreateAPIView,
            ItemDetailAPIView,
            WarehouseListCreateAPIView,
            WarehouseDetailAPIView,
        )

        views = (
            ItemListCreateAPIView,
            ItemDetailAPIView,
            WarehouseListCreateAPIView,
            WarehouseDetailAPIView,
        )
        for view in views:
            with self.subTest(view=view.__name__):
                self.assertTrue(issubclass(view, ExplicitApplicationTenantAPIView))

    def test_inventory_master_data_presentation_has_no_legacy_tenant_model_access(self):
        source = (
            Path(__file__).parent
            .joinpath("presentation", "master_data_views.py")
            .read_text(encoding="utf-8")
        )
        self.assertNotRegex(source, r"request\.(business|membership|role)\b")



class InventoryReservationsTenantDtoArchitectureTests(SimpleTestCase):
    def test_inventory_reservation_views_use_application_tenant_base(self):
        from inventory.presentation.reservation_views import (
            ReservationListCreateAPIView,
            ReservationDetailAPIView,
            ReservationAvailabilityAPIView,
        )

        views = (
            ReservationListCreateAPIView,
            ReservationDetailAPIView,
            ReservationAvailabilityAPIView,
        )
        for view in views:
            with self.subTest(view=view.__name__):
                self.assertTrue(issubclass(view, ExplicitApplicationTenantAPIView))

    def test_inventory_reservation_presentation_has_no_legacy_tenant_model_access(self):
        source = (
            Path(__file__).parent
            .joinpath("presentation", "reservation_views.py")
            .read_text(encoding="utf-8")
        )
        self.assertNotRegex(source, r"request\.(business|membership|role)\b")
