from decimal import Decimal

from django.test import TestCase

from accounts.models import Business
from customer.models import Customer
from products.application.order_read import (
    OrderDetailQuery,
    OrderListQuery,
    OrderRead,
    OrderReadPage,
)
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
            "discount": Decimal("0.00"),
            "tax": Decimal("0.00"),
            "total_amount": Decimal("10.00"),
        }
        values.update(overrides)
        return Order.objects.create(**values)

    def query(self, *, filters=(), ordering="-created_at", offset=0, limit=20):
        return OrderListQuery(
            business_id=self.business.pk,
            filters=tuple(filters),
            ordering=ordering,
            offset=offset,
            limit=limit,
        )

    def test_list_is_tenant_scoped_and_returns_frozen_materialized_dtos(self):
        own = self.create_order()
        foreign = self.create_order(business=self.other_business)

        page = self.repository.list_orders(self.query())

        self.assertIsInstance(page, OrderReadPage)
        self.assertEqual(page.count, 1)
        self.assertEqual([row.id for row in page.results], [own.pk])
        self.assertIsInstance(page.results[0], OrderRead)
        self.assertNotEqual(page.results[0].id, foreign.pk)
        with self.assertRaises(AttributeError):
            page.results[0].id = 999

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
            self.query(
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
        self.assertEqual([row.id for row in page.results], [second.pk])
        self.assertEqual(page.results[0].total_amount, Decimal("30.00"))
        self.assertNotEqual(page.results[0].id, first.pk)

    def test_materializes_nested_customer_and_items(self):
        customer = Customer.objects.create(
            business=self.business, name="Test Guest", phone="123456"
        )
        order = self.create_order(customer=customer)
        item = OrderItem.objects.create(
            order=order,
            menu_item_name="Soup",
            quantity=2,
            unit_price=Decimal("5.00"),
            total_price=Decimal("10.00"),
            notes="Hot",
        )

        page = self.repository.list_orders(self.query())

        self.assertEqual(len(page.results), 1)
        result = page.results[0]
        self.assertEqual(result.customer.id, customer.pk)
        self.assertEqual(result.customer.name, "Test Guest")
        self.assertIsNone(result.customer.account)
        self.assertEqual(len(result.items), 1)
        self.assertEqual(result.items[0].id, item.pk)
        self.assertEqual(result.items[0].menu_item_name, "Soup")
        self.assertEqual(result.business.id, self.business.pk)

    def test_detail_lookup_is_tenant_scoped_and_materialized(self):
        own = self.create_order()
        foreign = self.create_order(business=self.other_business)

        result = self.repository.get_order(
            OrderDetailQuery(business_id=self.business.pk, order_id=own.pk)
        )
        missing = self.repository.get_order(
            OrderDetailQuery(business_id=self.business.pk, order_id=foreign.pk)
        )

        self.assertIsInstance(result, OrderRead)
        self.assertEqual(result.id, own.pk)
        self.assertIsNone(missing)

    def test_zero_limit_returns_count_without_rows(self):
        self.create_order()
        page = self.repository.list_orders(self.query(limit=0))
        self.assertEqual(page.count, 1)
        self.assertEqual(page.results, ())
