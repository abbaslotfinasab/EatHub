from products.application.order_refund_recovery import OrderRefundRecoveryResult
from products.application.ports.order_refund_read_repository import (
    OrderRefundReadRepository,
)


class GetOrderRefundRecovery:
    """Application query for retrieving a tenant-scoped refund receipt."""

    def __init__(self, repository: OrderRefundReadRepository):
        self._repository = repository

    def execute(
        self, *, business_id: int, order_id: int
    ) -> OrderRefundRecoveryResult | None:
        return self._repository.get_recovery_state_for_business(
            business_id, order_id
        )
