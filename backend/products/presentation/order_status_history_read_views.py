from django.http import Http404
from rest_framework.exceptions import PermissionDenied
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from accounts.views import ExplicitApplicationTenantAPIView
from core.enums import PermissionCode
from products.bootstrap import get_order_status_history


def _require_order_view_permission(request):
    if PermissionCode.ORDERS_VIEW not in request.permissions:
        raise PermissionDenied("You do not have permission to view orders.")


class OrderStatusHistoryAPIView(ExplicitApplicationTenantAPIView):
    """Return chronological, tenant-scoped status history for an order."""

    permission_classes = [IsAuthenticated]

    def get(self, request, order_id):
        _require_order_view_permission(request)
        result = get_order_status_history(
            business_id=request.business_id,
            order_id=order_id,
        )
        if result is None:
            raise Http404
        return Response({
            "order_id": result.order_id,
            "history": [
                {
                    "id": entry.id,
                    "from_status": entry.from_status,
                    "to_status": entry.to_status,
                    "actor": (
                        {"id": entry.actor_id, "name": entry.actor_name}
                        if entry.actor_id else None
                    ),
                    "created_at": entry.created_at,
                }
                for entry in result.history
            ],
        })
