from accounts.models import Business
from products.services.order_service import OrderService


class CreateOrderRefund:
    """Application boundary for tenant-scoped order refunds."""

    def execute(
        self,
        *,
        business_id,
        order_id,
        user,
        idempotency_key,
        reason,
        reference="",
        amount=None,
        confirm_external_refund=False,
    ):
        business = Business.objects.get(pk=business_id)
        return OrderService.refund_order(
            business=business,
            order_id=order_id,
            user=user,
            idempotency_key=idempotency_key,
            reason=reason,
            reference=reference,
            amount=amount,
            confirm_external_refund=confirm_external_refund,
        )
