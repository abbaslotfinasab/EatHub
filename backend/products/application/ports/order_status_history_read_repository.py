from typing import Protocol

from products.application.order_status_history_read import OrderStatusHistoryResult


class OrderStatusHistoryReadRepository(Protocol):
    """Read boundary for tenant-scoped immutable order status history."""

    def list_for_order(
        self, business_id: int, order_id: int
    ) -> OrderStatusHistoryResult | None: ...
