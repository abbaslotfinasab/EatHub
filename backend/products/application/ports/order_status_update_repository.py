from typing import Protocol

from products.application.order_status_update_result import OrderStatusUpdateResult


class OrderStatusUpdateRepository(Protocol):
    """Persistence boundary for tenant-scoped order and payment state changes."""

    def update_status(
        self,
        *,
        business_id: int,
        order_id: int,
        actor_id: int | None,
        status: str | None = None,
        payment_status: str | None = None,
        payment_method: str | None = None,
    ) -> OrderStatusUpdateResult: ...
