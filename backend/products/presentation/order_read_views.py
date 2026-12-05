from django.http import Http404
from rest_framework.exceptions import PermissionDenied
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from accounts.views import ExplicitApplicationTenantAPIView
from core.enums import PermissionCode
from products.bootstrap import list_orders_read, get_order_detail_read
from products.pagination import OrderListPagination
from products.serializers.order_serializer import OrderSerializer


def _require_order_view_permission(request):
    if PermissionCode.ORDERS_VIEW not in request.permissions:
        raise PermissionDenied("You do not have permission to view orders.")


class OrderListAPIView(ExplicitApplicationTenantAPIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        _require_order_view_permission(request)
        filters = {
            key: request.query_params.get(key, "")
            for key in (
                "search", "status", "order_type", "payment_status",
                "payment_method", "from_date", "to_date", "min_total", "max_total",
            )
        }
        ordering = request.query_params.get("ordering", "-created_at")
        paginator = OrderListPagination()
        size = paginator.get_page_size(request) or paginator.page_size
        count_page = list_orders_read(
            business_id=request.business_id,
            filters=filters,
            ordering=ordering,
            offset=0,
            limit=0,
        )
        page_indexes = paginator.paginate_queryset(
            range(count_page.count), request, view=self
        )
        offset = max(paginator.page.start_index() - 1, 0)
        page = list_orders_read(
            business_id=request.business_id,
            filters=filters,
            ordering=ordering,
            offset=offset,
            limit=len(page_indexes),
        )
        serializer = OrderSerializer(
            page.results, many=True, context={"request": request}
        )
        return paginator.get_paginated_response(serializer.data)


class OrderDetailAPIView(ExplicitApplicationTenantAPIView):
    permission_classes = [IsAuthenticated]

    def get(self, request, pk):
        _require_order_view_permission(request)
        order = get_order_detail_read(
            business_id=request.business_id,
            order_id=pk,
        )
        if order is None:
            raise Http404
        return Response(
            OrderSerializer(order, context={"request": request}).data
        )
