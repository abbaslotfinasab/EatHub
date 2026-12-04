from dataclasses import dataclass

from products.application.order_refund_result import OrderRefundResult


@dataclass(frozen=True)
class OrderRefundRecoveryResult:
    """ORM-free snapshot used to recover a completed order refund."""

    order_id: int
    payment_status: str
    refunds: tuple[OrderRefundResult, ...]
