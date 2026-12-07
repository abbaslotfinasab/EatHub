from typing import Protocol

from products.application.order_actual_consumption_read import (
    OrderActualConsumptionReadResult,
)


class OrderActualConsumptionReadRepository(Protocol):
    """Read boundary for tenant-scoped actual order consumption."""

    def get_for_order(
        self, business_id: int, order_id: int
    ) -> OrderActualConsumptionReadResult | None: ...
