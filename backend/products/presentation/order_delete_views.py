from django.http import Http404
from rest_framework.exceptions import PermissionDenied
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework import status

from accounts.views import ExplicitApplicationTenantAPIView
from core.enums import PermissionCode
from products.infrastructure.django.order_read_repository import DjangoOrderReadRepository
from products.services.order_service import OrderService


class OrderDeleteAPIView(ExplicitApplicationTenantAPIView):
    """Delete an order after a scalar, tenant-scoped lookup."""

    permission_classes = [IsAuthenticated]

    def delete(self, request, pk):
        if PermissionCode.ORDERS_DELETE not in request.permissions:
            raise PermissionDenied("You do not have permission to delete orders.")

        order = DjangoOrderReadRepository().get_for_business(
            request.business_id,
            pk,
        )
        if order is None:
            raise Http404

        OrderService.delete_order(order, user=request.user)
        return Response(status=status.HTTP_204_NO_CONTENT)
