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

        deletion_error = None
        try:
            deleted = delete_order(
                business_id=request.business_id,
                order_id=pk,
                actor_id=request.user.pk,
            )
        except OrderDeletionBlocked as error:
            deletion_error = str(error)

        if deletion_error is not None:
            return Response(
                {"detail": deletion_error},
                status=status.HTTP_400_BAD_REQUEST,
            )

        if not deleted:
            raise Http404
        return Response(status=status.HTTP_204_NO_CONTENT)
