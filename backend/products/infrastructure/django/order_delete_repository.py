"""Django persistence adapter for safe, tenant-scoped order deletion."""

from django.db import transaction

from core.models import ActivityLog
from products.application.order_deletion import OrderDeletionSnapshot
from products.models import (
    CustomerTransaction,
    Order,
    OrderItemRecipeSnapshot,
)


class DjangoOrderDeleteRepository:
    """Lock, inspect, audit, and delete an order inside one transaction."""

    def get_deletion_snapshot(
        self, *, business_id: int, order_id: int
    ) -> OrderDeletionSnapshot | None:
        order = (
            Order.objects.select_for_update()
            .filter(business_id=business_id, pk=order_id)
            .values("status", "payment_status")
            .first()
        )
        if order is None:
            return None

        return OrderDeletionSnapshot(
            status=order["status"],
            payment_status=order["payment_status"],
            has_inventory_history=OrderItemRecipeSnapshot.objects.filter(
                order_id=order_id
            ).exists(),
            has_wallet_transactions=CustomerTransaction.objects.filter(
                order_id=order_id
            ).exists(),
        )

    def record_delete_activity(
        self, *, business_id: int, order_id: int, actor_id: int | None
    ) -> None:
        ActivityLog.objects.create(
            business_id=business_id,
            user_id=actor_id,
            action=ActivityLog.Action.DELETE,
            title="سفارش حذف شد",
            description=f"سفارش شماره {order_id} حذف شد.",
            entity_type="order",
            entity_id=order_id,
        )

    def delete_order(self, *, business_id: int, order_id: int) -> bool:
        deleted, _ = Order.objects.filter(
            business_id=business_id,
            pk=order_id,
        ).delete()
        return deleted > 0
