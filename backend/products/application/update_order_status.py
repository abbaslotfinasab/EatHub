from products.application.ports.order_status_update_repository import (
    OrderStatusUpdateRepository,
)
from products.application.order_status_update_result import OrderStatusUpdateResult


class UpdateOrderStatus:
    """Application use case for tenant-scoped order status mutations."""

    def __init__(self, repository: OrderStatusUpdateRepository):
        self.repository = repository

    def execute(
        self,
        *,
        business_id: int,
        order_id: int,
        actor_id: int | None,
        status: str | None = None,
        payment_status: str | None = None,
        payment_method: str | None = None,
    ) -> OrderStatusUpdateResult:
        return self.repository.update_status(
            business_id=business_id,
            order_id=order_id,
            actor_id=actor_id,
            status=status,
            payment_status=payment_status,
            payment_method=payment_method,
        )
