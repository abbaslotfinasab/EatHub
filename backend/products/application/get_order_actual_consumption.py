from products.application.order_actual_consumption_read import (
    OrderActualConsumptionReadResult,
)
from products.application.ports.order_actual_consumption_read_repository import (
    OrderActualConsumptionReadRepository,
)


class GetOrderActualConsumption:
    """Application query for actual consumption against an order's requirements."""

    def __init__(self, repository: OrderActualConsumptionReadRepository):
        self._repository = repository

    def execute(
        self, *, business_id: int, order_id: int
    ) -> OrderActualConsumptionReadResult | None:
        return self._repository.get_for_order(business_id, order_id)
