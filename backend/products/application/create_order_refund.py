from decimal import Decimal
from uuid import UUID

from products.application.order_refund_result import OrderRefundResult
from products.application.ports.order_refund_repository import OrderRefundRepository


class CreateOrderRefund:
    """Application use case for creating or recovering a tenant-scoped refund."""

    def __init__(self, repository: OrderRefundRepository):
        self._repository = repository

    def execute(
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
    ) -> OrderRefundResult:
        values = {
            "business_id": business_id,
            "order_id": order_id,
            "actor_id": actor_id,
            "idempotency_key": idempotency_key,
            "reason": reason,
            "reference": reference,
            "amount": amount,
            "confirm_external_refund": confirm_external_refund,
        }
        if any(value is not None for value in (
            expected_refund_amount_minor,
            expected_refund_currency,
            expected_original_payment_event_id,
        )):
            values.update({
                "expected_refund_amount_minor": expected_refund_amount_minor,
                "expected_refund_currency": expected_refund_currency,
                "expected_original_payment_event_id": expected_original_payment_event_id,
            })
        return self._repository.create_refund(**values)
