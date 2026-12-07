from django.http import Http404
from rest_framework import status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from accounts.views import ExplicitApplicationTenantAPIView
from products.bootstrap import delete_menu_item


class MenuItemDeleteAPIView(ExplicitApplicationTenantAPIView):
    permission_classes = [IsAuthenticated]

    def delete(self, request, pk):
        deleted = delete_menu_item(
            business_id=request.business_id,
            item_id=pk,
        )
        if not deleted:
            raise Http404

        return Response(status=status.HTTP_204_NO_CONTENT)
