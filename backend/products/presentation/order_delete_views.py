from django.http import Http404
from rest_framework.exceptions import PermissionDenied
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework import status

from accounts.views import ExplicitApplicationTenantAPIView
from core.enums import PermissionCode
from products.application.order_deletion import OrderDeletionBlocked
from products.bootstrap import delete_order


class OrderDeleteAPIView(ExplicitApplicationTenantAPIView):
    """Delete an order after a scalar, tenant-scoped lookup."""

    permission_classes = [IsAuthenticated]

    def delete(self, request, pk):
        if PermissionCode.ORDERS_DELETE not in request.permissions:
            raise PermissionDenied("You do not have permission to delete orders.")

        result = delete_order(
            business_id=request.business_id,
            order_id=pk,
            actor_id=request.user.pk,
        )
        if isinstance(result, OrderDeletionBlocked):
            return Response(
                {"detail": result.message},
                status=status.HTTP_400_BAD_REQUEST,
            )

        if not result:
            raise Http404
        return Response(status=status.HTTP_204_NO_CONTENT)
