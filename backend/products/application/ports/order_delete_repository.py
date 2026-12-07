from typing import Protocol

from products.application.order_deletion import OrderDeletionSnapshot


class OrderDeleteRepository(Protocol):
    """Persistence boundary for safely deleting a tenant-owned order."""

    def get_deletion_snapshot(
        self, *, business_id: int, order_id: int
    ) -> OrderDeletionSnapshot | None: ...

    def record_delete_activity(
        self, *, business_id: int, order_id: int, actor_id: int | None
    ) -> None: ...

    def delete_order(self, *, business_id: int, order_id: int) -> bool: ...
