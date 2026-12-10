from rest_framework.exceptions import PermissionDenied
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from accounts.views import ExplicitApplicationTenantAPIView
from core.enums import PermissionCode
from products.bootstrap import create_order, get_order_for_business
from products.serializers.order_serializer import CreateOrderInputSerializer, OrderSerializer


class OrderCreateAPIView(ExplicitApplicationTenantAPIView):
    permission_classes = [IsAuthenticated]

    def post(self, request):
        if PermissionCode.ORDERS_CREATE not in request.permissions:
            raise PermissionDenied("You do not have permission to create orders.")

        serializer = CreateOrderInputSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        order_id = create_order(
            business_id=request.business_id,
            validated_data=serializer.validated_data,
            actor_id=request.user.pk,
        )
        order = get_order_for_business(
            business_id=request.business_id,
            order_id=order_id,
        )
        return Response(
            OrderSerializer(order, context={"request": request}).data,
            status=201,
        )
