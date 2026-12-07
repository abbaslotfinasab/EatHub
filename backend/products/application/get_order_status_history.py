from products.application.order_status_history_read import OrderStatusHistoryResult
from products.application.ports.order_status_history_read_repository import (
    OrderStatusHistoryReadRepository,
)


class GetOrderStatusHistory:
    """Application query for retrieving an order's status audit history."""

    def __init__(self, repository: OrderStatusHistoryReadRepository):
        self._repository = repository

    def execute(
        self, *, business_id: int, order_id: int
    ) -> OrderStatusHistoryResult | None:
        return self._repository.list_for_order(business_id, order_id)
