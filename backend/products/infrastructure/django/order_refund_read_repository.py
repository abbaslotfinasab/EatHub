"""Tenant-scoped, lock-aware read access for refund recovery."""

from products.application.order_refund_recovery import OrderRefundRecoveryResult
from products.application.order_refund_result import OrderRefundResult
from products.models import Order, OrderRefund


class DjangoOrderRefundReadRepository:
    """Read refund recovery state and map ORM records to application DTOs.

    The caller owns the surrounding transaction.atomic() block. The Order
    row lock coordinates recovery with refund creation, which locks the same
    row before changing payment state. Refund rows remain unlocked and ordered
    by primary key, matching the established GET behavior.
    """

    def get_recovery_state_for_business(
        self, business_id: int, order_id: int
    ) -> OrderRefundRecoveryResult | None:
        order = (
            Order.objects.select_for_update()
            .filter(pk=order_id, business_id=business_id)
            .first()
        )
        if order is None:
            return None

        refunds = tuple(
            OrderRefundResult(
                id=refund.pk,
                order_id=refund.order_id,
                payment_method=refund.payment_method,
                amount=refund.amount,
                reason=refund.reason,
                reference=refund.reference,
                created_at=refund.created_at,
                idempotency_key=refund.idempotency_key,
                currency=refund.currency,
                amount_minor=refund.amount_minor,
                external_refund_confirmed=refund.external_refund_confirmed,
                original_payment_event_id=refund.original_payment_event_id,
            )
            for refund in OrderRefund.objects.filter(
                order_id=order.pk,
                business_id=business_id,
            ).order_by("pk")
        )
        return OrderRefundRecoveryResult(
            order_id=order.pk,
            payment_status=order.payment_status,
            refunds=refunds,
        )
