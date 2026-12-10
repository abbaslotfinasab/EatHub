from products.application.order_read import OrderListQuery, OrderReadPage
from products.application.ports.order_read_repository import OrderReadRepository


class ListOrders:
    """Application query for a paginated, tenant-scoped order list."""

    def __init__(self, repository: OrderReadRepository):
        self._repository = repository

    def execute(
        self,
        *,
        business_id: int,
        filters: dict[str, str],
        ordering: str,
        offset: int,
        limit: int,
    ) -> OrderReadPage:
        if offset < 0 or limit < 0:
            raise ValueError("Order read pagination must be non-negative.")
        return self._repository.list_orders(
            OrderListQuery(
                business_id=business_id,
                filters=tuple(sorted(filters.items())),
                ordering=ordering,
                offset=offset,
                limit=limit,
            )
        )
