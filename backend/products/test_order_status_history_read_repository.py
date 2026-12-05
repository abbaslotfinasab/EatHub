from django.test import TestCase

from accounts.models import Business, User
from products.application.order_status_history_read import (
    OrderStatusHistoryRead,
    OrderStatusHistoryResult,
)
from products.infrastructure.django.order_status_history_read_repository import (
    DjangoOrderStatusHistoryReadRepository,
)
from products.models import Order, OrderStatusHistory


class DjangoOrderStatusHistoryReadRepositoryTests(TestCase):
    def setUp(self):
        self.business = Business.objects.create(name="Status History Read Business")
        self.other_business = Business.objects.create(name="Other Status History Business")
        self.actor = User.objects.create_user(
            email="status-history-reader@example.test",
            password="test-password",
            name="Status History Actor",
            number="88150",
        )
        self.order = Order.objects.create(
            business=self.business,
            order_type=Order.OrderType.TAKEAWAY,
            status=Order.Status.PENDING,
        )
        self.repository = DjangoOrderStatusHistoryReadRepository()

    def _entry(self, **overrides):
        values = {
            "business": self.business,
            "order_id_snapshot": self.order.pk,
            "from_status": Order.Status.PENDING,
            "to_status": Order.Status.CONFIRMED,
            "actor": self.actor,
        }
        values.update(overrides)
        return OrderStatusHistory.objects.create(**values)

    def test_maps_history_and_actor_to_immutable_application_dto(self):
        entry = self._entry()

        result = self.repository.list_for_order(self.business.pk, self.order.pk)

        self.assertIsInstance(result, OrderStatusHistoryResult)
        self.assertEqual(result.order_id, self.order.pk)
        self.assertEqual(len(result.history), 1)
        mapped = result.history[0]
        self.assertIsInstance(mapped, OrderStatusHistoryRead)
        self.assertEqual(mapped.id, entry.pk)
        self.assertEqual(mapped.from_status, entry.from_status)
        self.assertEqual(mapped.to_status, entry.to_status)
        self.assertEqual(mapped.actor_id, self.actor.pk)
        self.assertEqual(mapped.actor_name, self.actor.name)
        self.assertEqual(mapped.created_at, entry.created_at)

    def test_hides_order_and_history_from_another_business(self):
        self._entry()

        result = self.repository.list_for_order(
            self.other_business.pk,
            self.order.pk,
        )

        self.assertIsNone(result)

    def test_orders_history_chronologically_and_handles_missing_actor(self):
        first = self._entry(actor=None)
        second = self._entry(
            from_status=Order.Status.CONFIRMED,
            to_status=Order.Status.READY,
        )

        result = self.repository.list_for_order(self.business.pk, self.order.pk)

        expected = sorted((first, second), key=lambda entry: (entry.created_at, entry.pk))
        self.assertEqual(
            [entry.id for entry in result.history],
            [entry.pk for entry in expected],
        )
        first_result = next(entry for entry in result.history if entry.id == first.pk)
        self.assertIsNone(first_result.actor_id)
        self.assertIsNone(first_result.actor_name)
