from django.db import transaction
from rest_framework.exceptions import PermissionDenied
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from accounts.views import ExplicitApplicationTenantAPIView
from core.enums import PermissionCode
from products.application.create_order import CreateOrder
from products.serializers.order_serializer import (
    CreateOrderInputSerializer,
    OrderSerializer,
)


class OrderCreateAPIView(ExplicitApplicationTenantAPIView):
    permission_classes = [IsAuthenticated]

    @transaction.atomic
    def post(self, request):
        if PermissionCode.ORDERS_CREATE not in request.permissions:
            raise PermissionDenied("You do not have permission to create orders.")

        serializer = CreateOrderInputSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        order = CreateOrder().execute(
            business_id=request.business_id,
            validated_data=serializer.validated_data,
            user=request.user,
            idempotency_key=serializer.validated_data["idempotency_key"],
        )

        return Response(
            OrderSerializer(order).data,
            status=201,
        )
