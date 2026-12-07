from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from uuid import UUID


@dataclass(frozen=True)
class OrderRefundResult:
    """ORM-free result returned by the order refund application boundary."""

    id: int
    order_id: int
    payment_method: str
    amount: Decimal
    reason: str
    reference: str
    created_at: datetime
    idempotency_key: UUID
