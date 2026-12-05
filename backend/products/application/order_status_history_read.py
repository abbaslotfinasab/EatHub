from dataclasses import dataclass
from datetime import datetime


@dataclass(frozen=True)
class OrderStatusHistoryRead:
    """ORM-free snapshot of one immutable order status transition."""

    id: int
    from_status: str | None
    to_status: str
    actor_id: int | None
    actor_name: str | None
    created_at: datetime


@dataclass(frozen=True)
class OrderStatusHistoryResult:
    """Tenant-scoped chronological status history for one visible order."""

    order_id: int
    history: tuple[OrderStatusHistoryRead, ...]
