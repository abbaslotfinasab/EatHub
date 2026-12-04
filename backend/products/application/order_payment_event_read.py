from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Any


@dataclass(frozen=True)
class OrderPaymentEventRead:
    """ORM-free snapshot of one immutable order payment audit event."""

    id: int
    event_type: str
    from_payment_status: str | None
    to_payment_status: str | None
    from_payment_method: str | None
    to_payment_method: str | None
    from_total_amount: Decimal | None
    to_total_amount: Decimal | None
    metadata: dict[str, Any]
    actor_id: int | None
    actor_name: str | None
    created_at: datetime


@dataclass(frozen=True)
class OrderPaymentEventsResult:
    """Tenant-scoped order payment event history."""

    order_id: int
    events: tuple[OrderPaymentEventRead, ...]
