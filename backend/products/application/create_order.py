from products.application.create_order_data import CreateOrderData
from products.application.ports.create_order_repository import CreateOrderRepository


class CreateOrder:
    """Create an order using scalar tenant identity and a persistence port."""

    def __init__(self, repository: CreateOrderRepository):
        self._repository = repository

    def execute(
        self, *, business_id: int, actor_id: int | None, data: CreateOrderData
    ) -> int:
        return self._repository.create_order(
            business_id=business_id,
            actor_id=actor_id,
            data=data,
        )
