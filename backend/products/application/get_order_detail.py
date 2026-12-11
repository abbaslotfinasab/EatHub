from products.application.order_read import OrderDetailQuery, OrderRead
from products.application.ports.order_read_repository import OrderReadRepository


class GetOrderDetail:
    """Application query for one tenant-scoped, materialized order."""

    def __init__(self, repository: OrderReadRepository):
        self._repository = repository

    def execute(self, *, business_id: int, order_id: int) -> OrderRead | None:
        return self._repository.get_order(
            OrderDetailQuery(business_id=business_id, order_id=order_id)
        )
