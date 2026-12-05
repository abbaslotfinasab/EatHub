from typing import Protocol

from products.application.order_read import (
    OrderDetailQuery,
    OrderListQuery,
    OrderReadPage,
)


class OrderReadRepository(Protocol):
    """Tenant-scoped materialized order read boundary."""

    def list_orders(self, query: OrderListQuery) -> OrderReadPage: ...

    def get_order(self, query: OrderDetailQuery): ...
