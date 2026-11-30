from django.http import Http404
from rest_framework.exceptions import PermissionDenied
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from accounts.views import ExplicitApplicationTenantAPIView
from core.enums import PermissionCode
from products.infrastructure.django.order_read_repository import DjangoOrderReadRepository


def _require_order_view_permission(request):
    if PermissionCode.ORDERS_VIEW not in request.permissions:
        raise PermissionDenied("You do not have permission to view orders.")


class OrderStatusHistoryAPIView(ExplicitApplicationTenantAPIView):
    """Return chronological, tenant-scoped status history for an order."""

    permission_classes = [IsAuthenticated]

    def get(self, request, order_id):
        _require_order_view_permission(request)
        repository = DjangoOrderReadRepository()
        order = repository.get_for_business(request.business_id, order_id)
        if order is None:
            raise Http404
        history = repository.list_status_history_for_business(
            request.business_id, order.pk,
        )
        return Response({
            "order_id": order.pk,
            "history": [
                {
                    "id": entry.pk,
                    "from_status": entry.from_status,
                    "to_status": entry.to_status,
                    "actor": (
                        {"id": entry.actor_id, "name": entry.actor.name}
                        if entry.actor_id else None
                    ),
                    "created_at": entry.created_at,
                }
                for entry in history
            ],
        })
