from django.http import Http404
from rest_framework.exceptions import PermissionDenied
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from accounts.views import ExplicitApplicationTenantAPIView
from core.enums import PermissionCode
from products.infrastructure.django.order_read_repository import DjangoOrderReadRepository
from products.pagination import OrderListPagination
from products.serializers.order_serializer import OrderSerializer


def _require_order_view_permission(request):
    if PermissionCode.ORDERS_VIEW not in request.permissions:
        raise PermissionDenied("You do not have permission to view orders.")


class OrderListAPIView(ExplicitApplicationTenantAPIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        _require_order_view_permission(request)
        orders = DjangoOrderReadRepository().list_for_business(
            request.business_id,
            request.query_params,
        )
        paginator = OrderListPagination()
        page = paginator.paginate_queryset(orders, request, view=self)
        serializer = OrderSerializer(page, many=True)
        return paginator.get_paginated_response(serializer.data)


class OrderDetailAPIView(ExplicitApplicationTenantAPIView):
    permission_classes = [IsAuthenticated]

    def get(self, request, pk):
        _require_order_view_permission(request)
        order = DjangoOrderReadRepository().get_for_business(
            request.business_id,
            pk,
        )
        if order is None:
            raise Http404
        return Response(OrderSerializer(order).data)
