from django.test import SimpleTestCase

from products import views


class ObsoleteProductsViewCleanupTests(SimpleTestCase):
    def test_migrated_legacy_views_are_not_exported_from_products_views(self):
        obsolete_names = (
            "MenuListAPIView",
            "MenuDetailAPIView",
            "OrderListAPIView",
            "OrderDetailAPIView",
            "OrderStatusUpdateAPIView",
            "OrderStatusHistoryAPIView",
            "OrderPaymentEventListAPIView",
            "OrderActualConsumptionAPIView",
            "OrderRefundAPIView",
        )
        for name in obsolete_names:
            with self.subTest(view=name):
                self.assertFalse(hasattr(views, name))
