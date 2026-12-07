from typing import Protocol

from products.application.create_order_data import CreateOrderData


class CreateOrderRepository(Protocol):
    """Persistence boundary for creating an order from scalar application data."""

    def create_order(
        self, *, business_id: int, actor_id: int | None, data: CreateOrderData
    ) -> int:
        """Persist the order atomically and return its identifier."""
