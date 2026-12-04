from products.application.order_actual_consumption import (
    OrderActualConsumptionInput,
    OrderActualConsumptionResult,
)
from products.application.ports.order_actual_consumption_repository import (
    OrderActualConsumptionRepository,
)


class RecordOrderActualConsumption:
    """Application use case for recording actual inventory consumption."""

    def __init__(self, repository: OrderActualConsumptionRepository):
        self.repository = repository

    def execute(
        self, data: OrderActualConsumptionInput
    ) -> OrderActualConsumptionResult:
        return self.repository.record(data)
