from typing import Protocol

from products.application.order_refund_recovery import OrderRefundRecoveryResult


class OrderRefundReadRepository(Protocol):
    """Read boundary for tenant-scoped order refund recovery."""

    def get_recovery_state_for_business(
        self, business_id: int, order_id: int
    ) -> OrderRefundRecoveryResult | None: ...
