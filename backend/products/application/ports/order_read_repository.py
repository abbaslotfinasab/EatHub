from typing import Protocol

from products.application.order_read import (
    OrderDetailQuery,
    OrderListQuery,
    OrderRead,
    OrderReadPage,
)


class OrderReadRepository(Protocol):
    """Tenant-scoped, fully materialized Order read boundary."""

    def list_orders(self, query: OrderListQuery) -> OrderReadPage: ...

    def get_order(self, query: OrderDetailQuery) -> OrderRead | None: ...
