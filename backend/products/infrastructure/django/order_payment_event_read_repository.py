"""Tenant-scoped Django adapter for immutable order payment event reads."""

from products.application.order_payment_event_read import (
    OrderPaymentEventRead,
    OrderPaymentEventsResult,
)
from products.models import Order, OrderPaymentEvent


class DjangoOrderPaymentEventReadRepository:
    """Map tenant-scoped ORM records to immutable Application read DTOs."""

    def list_for_order(
        self, business_id: int, order_id: int
    ) -> OrderPaymentEventsResult | None:
        order = Order.objects.filter(
            business_id=business_id,
            pk=order_id,
        ).only("pk").first()
        if order is None:
            return None

        events = tuple(
            OrderPaymentEventRead(
                id=event.pk,
                event_type=event.event_type,
                from_payment_status=event.from_payment_status,
                to_payment_status=event.to_payment_status,
                from_payment_method=event.from_payment_method,
                to_payment_method=event.to_payment_method,
                from_total_amount=event.from_total_amount,
                to_total_amount=event.to_total_amount,
                metadata=event.metadata,
                actor_id=event.actor_id,
                actor_name=event.actor.name if event.actor_id else None,
                created_at=event.created_at,
            )
            for event in (
                OrderPaymentEvent.objects
                .filter(business_id=business_id, order_id_snapshot=order.pk)
                .select_related("actor")
                .order_by("created_at", "pk")
            )
        )
        return OrderPaymentEventsResult(order_id=order.pk, events=events)
