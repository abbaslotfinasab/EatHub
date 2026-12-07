from rest_framework.exceptions import PermissionDenied
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from accounts.views import ExplicitApplicationTenantAPIView
from core.enums import PermissionCode
from products.bootstrap import get_order_for_business, update_order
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

        updated_order_id = update_order(
            business_id=request.business_id,
            order_id=pk,
            actor_id=request.user.pk,
            validated_data=serializer.validated_data,
        )
        order = get_order_for_business(
            business_id=request.business_id,
            order_id=updated_order_id,
        )

        return Response(OrderSerializer(order).data)
