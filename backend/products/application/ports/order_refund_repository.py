from decimal import Decimal
from typing import Protocol
from uuid import UUID

from products.application.order_refund_result import OrderRefundResult


class OrderRefundRepository(Protocol):
    """Persistence boundary for tenant-scoped order refund creation."""

    def create_refund(
        self,
        *,
        business_id: int,
        order_id: int,
        actor_id: int,
        idempotency_key: UUID,
        reason: str,
        reference: str = "",
        amount: Decimal | None = None,
        confirm_external_refund: bool = False,
    ) -> OrderRefundResult: ...
