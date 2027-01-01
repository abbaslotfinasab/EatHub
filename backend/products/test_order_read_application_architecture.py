from dataclasses import FrozenInstanceError
from pathlib import Path

from django.test import SimpleTestCase

from products.application.get_order_detail import GetOrderDetail
from products.application.list_orders import ListOrders
from products.application.order_read import OrderRead, OrderReadPage


class FakeOrderReadRepository:
    def __init__(self):
        self.list_query = None
        self.detail_query = None

    def list_orders(self, query):
        self.list_query = query
        return OrderReadPage(count=1, results=())

    def get_order(self, query):
        self.detail_query = query
        return None


class OrderReadApplicationTests(SimpleTestCase):
    def test_list_query_passes_explicit_tenant_and_pagination(self):
        repository = FakeOrderReadRepository()
        result = ListOrders(repository).execute(
            business_id=31,
            filters={"status": "pending", "search": "42"},
            ordering="-created_at",
            offset=20,
            limit=10,
        )
        self.assertEqual(result.count, 1)
        self.assertEqual(repository.list_query.business_id, 31)
        self.assertEqual(repository.list_query.offset, 20)
        self.assertEqual(repository.list_query.limit, 10)
        self.assertEqual(dict(repository.list_query.filters)["status"], "pending")

    def test_list_rejects_negative_pagination(self):
        with self.assertRaises(ValueError):
            ListOrders(FakeOrderReadRepository()).execute(
                business_id=31, filters={}, ordering="-created_at",
                offset=-1, limit=10,
            )

    def test_detail_query_passes_explicit_tenant_and_order(self):
        repository = FakeOrderReadRepository()
        self.assertIsNone(
            GetOrderDetail(repository).execute(business_id=31, order_id=7)
        )
        self.assertEqual(repository.detail_query.business_id, 31)
        self.assertEqual(repository.detail_query.order_id, 7)

    def test_materialized_order_dto_is_frozen(self):
        from products.application.order_read import (
            BusinessRead, OrderRead, OrderReadPage,
        )
        from datetime import datetime, timezone
        from decimal import Decimal

        dto = OrderRead(
            id=1, customer=None, table=None,
            business=BusinessRead(1, "Cafe", "cafe", None, None, ""),
            order_type="takeaway", currency="GBP", status="pending",
            inventory_tracking_enabled=None, payment_method="cash",
            payment_status="pending", subtotal=Decimal("1"),
            discount=Decimal("0"), tax=Decimal("0"),
            total_amount=Decimal("1"), customer_balance=None,
            notes=None, created_at=datetime.now(timezone.utc),
            updated_at=datetime.now(timezone.utc), items=(),
        )
        with self.assertRaises(FrozenInstanceError):
            dto.id = 2
        self.assertIsInstance(OrderReadPage(count=1, results=(dto,)).results[0], OrderRead)

    def test_order_get_presentation_does_not_import_infrastructure(self):
        source = (
            Path(__file__).parent / "presentation" / "order_read_views.py"
        ).read_text(encoding="utf-8")
        self.assertNotIn("products.infrastructure", source)
        self.assertIn("list_orders_read", source)
        self.assertIn("get_order_detail_read", source)

    def test_order_serializer_has_no_customer_transaction_query(self):
        source = (
            Path(__file__).parent / "serializers" / "order_serializer.py"
        ).read_text(encoding="utf-8")
        self.assertNotIn("CustomerTransaction", source)
        order_serializer = source.split("class OrderSerializer", 1)[1].split(
            "class OrderStatusUpdateSerializer", 1
        )[0]
        self.assertNotIn(".objects", order_serializer)
