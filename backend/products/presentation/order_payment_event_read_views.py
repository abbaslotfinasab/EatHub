from django.http import Http404
from rest_framework.exceptions import PermissionDenied
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from accounts.views import ExplicitApplicationTenantAPIView
from core.enums import PermissionCode
from products.infrastructure.django.order_read_repository import DjangoOrderReadRepository


FINANCIAL_ROLE_CODES = {"OWNER", "MANAGER", "ACCOUNTANT"}


def _require_financial_access(request, message):
    if (
        request.role_code not in FINANCIAL_ROLE_CODES
        or PermissionCode.PAYMENTS_MANAGE not in request.permissions
    ):
        raise PermissionDenied(message)


class OrderPaymentEventListAPIView(ExplicitApplicationTenantAPIView):
    """Return immutable, tenant-scoped financial events for an order."""

    permission_classes = [IsAuthenticated]

    def get(self, request, order_id):
        _require_financial_access(
            request, "You do not have permission to view order payment history."
        )
        repository = DjangoOrderReadRepository()
        order = repository.get_for_business(request.business_id, order_id)
        if order is None:
            raise Http404
        events = repository.list_payment_events_for_business(
            request.business_id, order.pk,
        )
        response = Response({
            "order_id": order.pk,
            "events": [
                {
                    "id": event.pk,
                    "event_type": event.event_type,
                    "from_payment_status": event.from_payment_status,
                    "to_payment_status": event.to_payment_status,
                    "from_payment_method": event.from_payment_method,
                    "to_payment_method": event.to_payment_method,
                    "from_total_amount": (
                        str(event.from_total_amount)
                        if event.from_total_amount is not None else None
                    ),
                    "to_total_amount": (
                        str(event.to_total_amount)
                        if event.to_total_amount is not None else None
                    ),
                    "metadata": event.metadata,
                    "actor": (
                        {"id": event.actor_id, "name": event.actor.name}
                        if event.actor_id else None
                    ),
                    "created_at": event.created_at,
                }
                for event in events
            ],
        })
        response["Cache-Control"] = "no-store"
        return response
