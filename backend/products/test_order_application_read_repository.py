from decimal import Decimal

from django.test import TestCase
from django.utils import timezone

from accounts.models import Business
from products.application.order_read import OrderDetailQuery, OrderListQuery, OrderReadPage
from products.infrastructure.django.order_application_read_repository import (
    DjangoOrderApplicationReadRepository,
)
from products.models import Order, OrderItem


class DjangoOrderApplicationReadRepositoryTests(TestCase):
    def setUp(self):
        self.business = Business.objects.create(name="Application Read Business")
        self.other_business = Business.objects.create(name="Foreign Read Business")
        self.repository = DjangoOrderApplicationReadRepository()

    def create_order(self, business=None, **overrides):
        values = {
            "business": business or self.business,
            "order_type": Order.OrderType.DINE_IN,
            "status": Order.Status.PENDING,
            "payment_method": Order.PaymentMethod.CASH,
            "payment_status": Order.PaymentStatus.PENDING,
            "subtotal": Decimal("10.00"),
            "total_amount": Decimal("10.00"),
        }
        values.update(overrides)
        return Order.objects.create(**values)

    def test_list_is_tenant_scoped_and_returns_materialized_payloads(self):
        own = self.create_order()
        foreign = self.create_order(business=self.other_business)

        page = self.repository.list_orders(
            OrderListQuery(
                business_id=self.business.pk,
                filters=(),
                ordering="-created_at",
                offset=0,
                limit=20,
            )
        )

        self.assertIsInstance(page, OrderReadPage)
        self.assertEqual(page.count, 1)
        self.assertEqual([row["id"] for row in page.results], [own.pk])
        self.assertIsInstance(page.results, tuple)
        self.assertIsInstance(page.results[0], dict)
        self.assertEqual(page.results[0]["business"]["id"], self.business.pk)
        self.assertNotEqual(page.results[0]["id"], foreign.pk)

    def test_filters_ordering_and_pagination_are_applied_before_materialization(self):
        first = self.create_order(
            status=Order.Status.CONFIRMED,
            total_amount=Decimal("25.00"),
        )
        second = self.create_order(
            status=Order.Status.CONFIRMED,
            total_amount=Decimal("30.00"),
        )
        self.create_order(
            status=Order.Status.PENDING,
            total_amount=Decimal("50.00"),
        )

        page = self.repository.list_orders(
            OrderListQuery(
                business_id=self.business.pk,
                filters=(
                    ("status", Order.Status.CONFIRMED),
                    ("min_total", "20"),
                    ("max_total", "35"),
                ),
                ordering="total_amount",
                offset=1,
                limit=1,
            )
        )

        self.assertEqual(page.count, 2)
        self.assertEqual([row["id"] for row in page.results], [second.pk])
        self.assertEqual(page.results[0]["total_amount"], Decimal("30.00"))
        self.assertNotEqual(page.results[0]["id"], first.pk)

    def test_materializes_order_items_without_returning_queryset(self):
        order = self.create_order()
        item = OrderItem.objects.create(
            order=order,
            menu_item_name="Soup",
            quantity=2,
            unit_price=Decimal("5.00"),
            total_price=Decimal("10.00"),
            notes="Hot",
        )

        page = self.repository.list_orders(
            OrderListQuery(
                business_id=self.business.pk,
                filters=(("from_date", timezone.localdate().isoformat()),),
                ordering="-created_at",
                offset=0,
                limit=10,
            )
        )

        self.assertEqual(len(page.results), 1)
        self.assertEqual(
            page.results[0]["items"],
            [{
                "id": item.pk,
                "order_id": order.pk,
                "menu_item_id": None,
                "menu_item_name": "Soup",
                "catalog_product_id": None,
                "catalog_product_name": None,
                "quantity": 2,
                "unit_price": Decimal("5.00"),
                "total_price": Decimal("10.00"),
                "notes": "Hot",
            }],
        )

    def test_detail_lookup_is_tenant_scoped_and_materialized(self):
        own = self.create_order()
        foreign = self.create_order(business=self.other_business)

        result = self.repository.get_order(
            OrderDetailQuery(business_id=self.business.pk, order_id=own.pk)
        )
        missing = self.repository.get_order(
            OrderDetailQuery(business_id=self.business.pk, order_id=foreign.pk)
        )

        self.assertIsInstance(result, dict)
        self.assertEqual(result["id"], own.pk)
        self.assertIsNone(missing)
