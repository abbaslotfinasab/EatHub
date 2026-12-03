from typing import Protocol

from products.application.update_order_data import UpdateOrderData


class OrderUpdateRepository(Protocol):
    """Persistence boundary for tenant-scoped order updates."""

    def update_order(
        self,
        *,
        business_id: int,
        order_id: int,
        actor_id: int | None,
        data: UpdateOrderData,
    ) -> int: ...
