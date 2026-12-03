from products.application.order_deletion import (
    FINANCIAL_HISTORY_MESSAGE,
    INVENTORY_HISTORY_MESSAGE,
    OrderDeletionBlocked,
)
from products.application.ports.order_delete_repository import OrderDeleteRepository


class DeleteOrder:
    """Delete an order using scalar tenant identity and a persistence port."""

    _DELETABLE_STATUSES = {"pending", "cancelled", "failed"}
    _DELETABLE_PAYMENT_STATUSES = {"pending", "unpaid", "failed"}

    def __init__(self, repository: OrderDeleteRepository):
        self._repository = repository

    def execute(
        self, *, business_id: int, order_id: int, actor_id: int | None = None
    ) -> bool | OrderDeletionBlocked:
        snapshot = self._repository.get_deletion_snapshot(
            business_id=business_id,
            order_id=order_id,
        )
        if snapshot is None:
            return False

        if (
            snapshot.status not in self._DELETABLE_STATUSES
            or snapshot.has_inventory_history
        ):
            return OrderDeletionBlocked(INVENTORY_HISTORY_MESSAGE)

        if (
            snapshot.payment_status not in self._DELETABLE_PAYMENT_STATUSES
            or snapshot.has_wallet_transactions
        ):
            return OrderDeletionBlocked(FINANCIAL_HISTORY_MESSAGE)

        self._repository.record_delete_activity(
            business_id=business_id,
            order_id=order_id,
            actor_id=actor_id,
        )
        return self._repository.delete_order(
            business_id=business_id,
            order_id=order_id,
        )
