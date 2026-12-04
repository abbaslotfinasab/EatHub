"""Tenant-scoped Django adapter for immutable order status history reads."""

from products.application.order_status_history_read import (
    OrderStatusHistoryRead,
    OrderStatusHistoryResult,
)
from products.models import Order, OrderStatusHistory


class DjangoOrderStatusHistoryReadRepository:
    """Map tenant-scoped ORM records to immutable Application read DTOs."""

    def list_for_order(
        self, business_id: int, order_id: int
    ) -> OrderStatusHistoryResult | None:
        order = Order.objects.filter(
            business_id=business_id,
            pk=order_id,
        ).only("pk").first()
        if order is None:
            return None

        history = tuple(
            OrderStatusHistoryRead(
                id=entry.pk,
                from_status=entry.from_status,
                to_status=entry.to_status,
                actor_id=entry.actor_id,
                actor_name=entry.actor.name if entry.actor_id else None,
                created_at=entry.created_at,
            )
            for entry in (
                OrderStatusHistory.objects
                .filter(business_id=business_id, order_id_snapshot=order.pk)
                .select_related("actor")
                .order_by("created_at", "pk")
            )
        )
        return OrderStatusHistoryResult(order_id=order.pk, history=history)
