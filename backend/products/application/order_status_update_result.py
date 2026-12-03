from dataclasses import dataclass


@dataclass(frozen=True)
class OrderStatusUpdateResult:
    """Framework-independent response data for an order status mutation."""

    order_id: int
    status: str
    payment_status: str
    payment_method: str
