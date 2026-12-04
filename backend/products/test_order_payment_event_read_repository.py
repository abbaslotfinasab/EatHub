from decimal import Decimal

from django.test import TestCase

from accounts.models import Business, User
from products.application.order_payment_event_read import (
    OrderPaymentEventRead,
    OrderPaymentEventsResult,
)
from products.infrastructure.django.order_payment_event_read_repository import (
    DjangoOrderPaymentEventReadRepository,
)
from products.models import Order, OrderPaymentEvent


class DjangoOrderPaymentEventReadRepositoryTests(TestCase):
    def setUp(self):
        self.business = Business.objects.create(name="Payment Event Read Business")
        self.other_business = Business.objects.create(name="Other Payment Event Read Business")
        self.actor = User.objects.create_user(
            email="payment-event-reader@example.test",
            password="test-password",
            name="Payment Event Actor",
            number="88101",
        )
        self.order = Order.objects.create(
            business=self.business,
            order_type=Order.OrderType.TAKEAWAY,
            payment_method=Order.PaymentMethod.CASH,
            payment_status=Order.PaymentStatus.PENDING,
            total_amount=Decimal("21.00"),
        )
        self.repository = DjangoOrderPaymentEventReadRepository()

    def _event(self, **overrides):
        values = {
            "business": self.business,
            "order_id_snapshot": self.order.pk,
            "event_type": OrderPaymentEvent.EventType.PAYMENT_UPDATED,
            "from_payment_status": Order.PaymentStatus.PENDING,
            "to_payment_status": Order.PaymentStatus.FAILED,
            "from_payment_method": Order.PaymentMethod.CASH,
            "to_payment_method": Order.PaymentMethod.CARD,
            "from_total_amount": Decimal("21.00"),
            "to_total_amount": Decimal("19.00"),
            "metadata": {"audit_marker": "preserved"},
            "actor": self.actor,
        }
        values.update(overrides)
        return OrderPaymentEvent.objects.create(**values)

    def test_maps_event_and_actor_to_immutable_application_dto(self):
        event = self._event()

        result = self.repository.list_for_order(self.business.pk, self.order.pk)

        self.assertIsInstance(result, OrderPaymentEventsResult)
        self.assertEqual(result.order_id, self.order.pk)
        self.assertEqual(len(result.events), 1)
        mapped = result.events[0]
        self.assertIsInstance(mapped, OrderPaymentEventRead)
        self.assertEqual(mapped.id, event.pk)
        self.assertEqual(mapped.event_type, event.event_type)
        self.assertEqual(mapped.from_total_amount, Decimal("21.00"))
        self.assertEqual(mapped.to_total_amount, Decimal("19.00"))
        self.assertEqual(mapped.metadata, {"audit_marker": "preserved"})
        self.assertEqual(mapped.actor_id, self.actor.pk)
        self.assertEqual(mapped.actor_name, self.actor.name)

    def test_hides_order_and_events_from_another_business(self):
        event = self._event()

        result = self.repository.list_for_order(self.other_business.pk, self.order.pk)

        self.assertIsNone(result)
        self.assertNotIn(
            event.pk,
            [
                item.id
                for item in (
                    self.repository.list_for_order(self.other_business.pk, self.order.pk).events
                    if self.repository.list_for_order(self.other_business.pk, self.order.pk)
                    else ()
                )
            ],
        )

    def test_orders_events_chronologically_and_handles_missing_actor(self):
        first = self._event(actor=None)
        second = self._event(metadata={"sequence": 2})

        result = self.repository.list_for_order(self.business.pk, self.order.pk)

        self.assertEqual(
            [event.id for event in result.events],
            sorted([first.pk, second.pk], key=lambda event_id: next(
                event.created_at for event in (first, second) if event.pk == event_id
            )),
        )
        first_result = next(event for event in result.events if event.id == first.pk)
        self.assertIsNone(first_result.actor_id)
        self.assertIsNone(first_result.actor_name)
