from rest_framework.exceptions import PermissionDenied
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from accounts.views import ExplicitApplicationTenantAPIView
from core.enums import PermissionCode
from products.application.update_order import UpdateOrder
from products.serializers.order_serializer import (
    OrderSerializer,
    UpdateOrderInputSerializer,
)


FINANCIAL_ROLE_CODES = {"OWNER", "MANAGER", "ACCOUNTANT"}


def _require_financial_access(request, message):
    if (
        request.role_code not in FINANCIAL_ROLE_CODES
        or PermissionCode.PAYMENTS_MANAGE not in request.permissions
    ):
        raise PermissionDenied(message)


class OrderUpdateAPIView(ExplicitApplicationTenantAPIView):
    """Update an order using server-resolved scalar tenant context."""

    permission_classes = [IsAuthenticated]

    def patch(self, request, pk):
        if PermissionCode.ORDERS_UPDATE not in request.permissions:
            raise PermissionDenied("You do not have permission to update orders.")

        serializer = UpdateOrderInputSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        if {"customer", "items", "discount", "tax"}.intersection(serializer.validated_data):
            _require_financial_access(
                request, "You do not have permission to change order financials."
            )

        order = UpdateOrder().execute(
            business_id=request.business_id,
            order_id=pk,
            validated_data=serializer.validated_data,
            user=request.user,
        )

        return Response(OrderSerializer(order).data)
