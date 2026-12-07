from products.application.ports.order_update_repository import OrderUpdateRepository
from products.application.update_order_data import UpdateOrderData


class UpdateOrder:
    """Update an order through a persistence port using scalar tenant identity."""

    def __init__(self, repository: OrderUpdateRepository):
        self._repository = repository

    def execute(
        self,
        *,
        business_id: int,
        order_id: int,
        actor_id: int | None,
        data: UpdateOrderData,
    ) -> int:
        return self._repository.update_order(
            business_id=business_id,
            order_id=order_id,
            actor_id=actor_id,
            data=data,
        )
