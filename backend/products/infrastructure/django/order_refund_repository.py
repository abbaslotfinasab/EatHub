"""Django adapter for the tenant-scoped order refund application port."""

from django.contrib.auth import get_user_model

from accounts.models import Business
from products.application.order_refund_result import OrderRefundResult
from products.services.order_service import OrderService


class DjangoOrderRefundRepository:
    """Keep ORM resolution and the legacy atomic financial workflow in infrastructure."""

    def create_refund(
        self,
        *,
        business_id,
        order_id,
        actor_id,
        idempotency_key,
        reason,
        reference="",
        amount=None,
        confirm_external_refund=False,
        expected_refund_amount_minor=None,
        expected_refund_currency=None,
        expected_original_payment_event_id=None,
    ):
        business = Business.objects.get(pk=business_id)
        actor = get_user_model().objects.get(pk=actor_id)
        refund = OrderService.refund_order(
            business=business,
            order_id=order_id,
            user=actor,
            idempotency_key=idempotency_key,
            reason=reason,
            reference=reference,
            amount=amount,
            confirm_external_refund=confirm_external_refund,
            expected_refund_amount_minor=expected_refund_amount_minor,
            expected_refund_currency=expected_refund_currency,
            expected_original_payment_event_id=expected_original_payment_event_id,
        )
        return OrderRefundResult(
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
