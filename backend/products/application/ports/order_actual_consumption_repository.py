from typing import Protocol

from products.application.order_actual_consumption import (
    OrderActualConsumptionInput,
    OrderActualConsumptionResult,
)


class OrderActualConsumptionRepository(Protocol):
    """Boundary for recording tenant-scoped actual order consumption."""

    def record(
        self, data: OrderActualConsumptionInput
    ) -> OrderActualConsumptionResult: ...
