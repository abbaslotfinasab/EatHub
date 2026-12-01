from django.db import transaction
from django.http import Http404
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from accounts.views import ExplicitApplicationTenantAPIView
from core.enums import PermissionCode
from products.application.create_order_refund import CreateOrderRefund
from products.infrastructure.django.order_refund_read_repository import (
    DjangoOrderRefundReadRepository,
)
from products.models import Order
from products.serializers.order_serializer import OrderRefundInputSerializer


FINANCIAL_ROLE_CODES = {"OWNER", "MANAGER", "ACCOUNTANT"}


def _require_financial_access(request, message):
    if (
        request.role_code not in FINANCIAL_ROLE_CODES
        or PermissionCode.PAYMENTS_MANAGE not in request.permissions
    ):
        raise PermissionDenied(message)


class OrderRefundAPIView(ExplicitApplicationTenantAPIView):
    """Create and recover refunds using scalar, server-resolved tenant context."""

    permission_classes = [IsAuthenticated]

    @staticmethod
    def _refund_response(refund):
        return {
            "id": refund.id,
            "order_id": refund.order_id,
            "payment_method": refund.payment_method,
            "amount": refund.amount,
            "reason": refund.reason,
            "reference": refund.reference,
            "created_at": refund.created_at,
            "idempotency_key": refund.idempotency_key,
            "status": Order.PaymentStatus.REFUNDED,
        }

    def get(self, request, order_id):
        _require_financial_access(
            request, "You do not have permission to view refunds."
        )

        # Keep the same transaction and order lock as the legacy recovery path.
        with transaction.atomic():
            order, refunds = (
                DjangoOrderRefundReadRepository().get_recovery_state_for_business(
                    request.business_id, order_id,
                )
            )
            if (
                order is None
                or order.payment_status != Order.PaymentStatus.REFUNDED
                or not refunds
            ):
                raise Http404("No completed refund exists for this order.")
            if len(refunds) != 1:
                raise ValidationError(
                    "Multiple refund records exist for this order; review its financial history."
                )
            refund = refunds[0]
            response = Response(self._refund_response(refund))
            response["Cache-Control"] = "no-store"
            return response

    def post(self, request, order_id):
        _require_financial_access(
            request, "You do not have permission to manage refunds."
        )

        serializer = OrderRefundInputSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        refund = CreateOrderRefund().execute(
            business_id=request.business_id,
            order_id=order_id,
            user=request.user,
            **serializer.validated_data,
        )
        response = Response(
            self._refund_response(refund), status=200
        )
        response["Cache-Control"] = "no-store"
        return response
