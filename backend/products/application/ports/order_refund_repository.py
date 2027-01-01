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
        expected_refund_amount_minor: int | None = None,
        expected_refund_currency: str | None = None,
        expected_original_payment_event_id: int | None = None,
    ) -> OrderRefundResult: ...
