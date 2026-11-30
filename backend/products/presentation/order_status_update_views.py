from rest_framework.exceptions import PermissionDenied
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from accounts.views import ExplicitApplicationTenantAPIView
from core.enums import PermissionCode
from products.application.update_order_status import UpdateOrderStatus
from products.models import Order
from products.serializers.order_serializer import OrderStatusUpdateSerializer


FINANCIAL_ROLE_CODES = {"OWNER", "MANAGER", "ACCOUNTANT"}


def _require_permission(request, permission, message):
    if permission not in request.permissions:
        raise PermissionDenied(message)


def _require_financial_access(request, message):
    if (
        request.role_code not in FINANCIAL_ROLE_CODES
        or PermissionCode.PAYMENTS_MANAGE not in request.permissions
    ):
        raise PermissionDenied(message)


class OrderStatusUpdateAPIView(ExplicitApplicationTenantAPIView):
    """Update order/payment state using server-resolved tenant DTO context."""

    permission_classes = [IsAuthenticated]

    def patch(self, request, order_id):
        serializer = OrderStatusUpdateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        changes = serializer.validated_data

        if "status" in changes:
            _require_permission(
                request,
                PermissionCode.ORDERS_UPDATE,
                "You do not have permission to update orders.",
            )
        if changes.get("status") == Order.Status.CANCELLED:
            _require_permission(
                request,
                PermissionCode.ORDERS_CANCEL,
                "You do not have permission to cancel orders.",
            )
        if changes.get("status") in {
            Order.Status.CONFIRMED,
            Order.Status.READY,
            Order.Status.CANCELLED,
            Order.Status.FAILED,
        }:
            _require_permission(
                request,
                PermissionCode.INVENTORY_ORDER_FULFILL,
                "You do not have permission to fulfill order inventory.",
            )
        if {"payment_status", "payment_method"}.intersection(changes):
            _require_financial_access(
                request, "You do not have permission to manage order payments."
            )

        order = UpdateOrderStatus().execute(
            business_id=request.business_id,
            order_id=order_id,
            user=request.user,
            **changes,
        )

        return Response({
            "id": order.id,
            "status": order.status,
            "payment_status": order.payment_status,
            "payment_method": order.payment_method,
        })
