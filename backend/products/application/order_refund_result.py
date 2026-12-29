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
    currency: str | None = None
    amount_minor: int | None = None
    external_refund_confirmed: bool = False
    original_payment_event_id: int | None = None
