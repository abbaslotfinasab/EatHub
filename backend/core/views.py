from rest_framework.views import APIView
from rest_framework.response import Response
from rest_framework import status
from rest_framework.permissions import IsAuthenticated
from django.utils import timezone

from accounts.views import ExplicitApplicationTenantAPIView
from products.bootstrap import list_orders_read
from core.pagination import DashboardRecentOrdersPagination
from core.serializers.DashboardSerializer import DashboardSerializer
from core.serializers.UploadSerializer import UploadSerializer
from core.services.DashboardService import DashboardService
from core.services.UploadService import UploadService


class UploadAPIView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request):
        serializer = UploadSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        result = UploadService.upload(
            serializer.validated_data["file"],
            purpose=serializer.validated_data["purpose"],
            user_id=request.user.pk,
        )
        return Response(result, status=status.HTTP_201_CREATED)


class DashboardAPIView(ExplicitApplicationTenantAPIView):

    def get(self, request):
        sales_period = request.query_params.get("sales_period", "weekly")
        if sales_period not in {"weekly", "monthly"}:
            return Response(
                {"sales_period": ["انتخاب بازه فروش معتبر نیست."]},
                status=status.HTTP_400_BAD_REQUEST,
            )

        data = DashboardService.get_dashboard(
            business_id=request.business_id,
            sales_period=sales_period,
        )

        paginator = DashboardRecentOrdersPagination()
        today = timezone.localdate().isoformat()
        recent_order_filters = {"from_date": today, "to_date": today}
        order_count = list_orders_read(
            business_id=request.business_id,
            filters=recent_order_filters,
            ordering="-created_at",
            offset=0,
            limit=0,
        ).count
        page_indexes = paginator.paginate_queryset(
            range(order_count),
            request,
            view=self,
        )
        recent_orders_page = list_orders_read(
            business_id=request.business_id,
            filters=recent_order_filters,
            ordering="-created_at",
            offset=max(paginator.page.start_index() - 1, 0),
            limit=len(page_indexes),
        )
        data["recent_orders"] = {
            "count": order_count,
            "next": paginator.get_next_link(),
            "previous": paginator.get_previous_link(),
            "results": recent_orders_page.results,
        }

        serializer = DashboardSerializer(data)
        return Response(serializer.data)
