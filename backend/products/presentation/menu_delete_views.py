from django.http import Http404
from rest_framework import status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from accounts.views import ExplicitApplicationTenantAPIView
from products.infrastructure.django.menu_write_repository import DjangoMenuWriteRepository
from products.services.menu_service import MenuService


class MenuDeleteAPIView(ExplicitApplicationTenantAPIView):
    permission_classes = [IsAuthenticated]

    def delete(self, request, pk):
        repository = DjangoMenuWriteRepository()
        menu = repository.get_menu_for_business(request.business_id, pk)
        if menu is None:
            raise Http404

        MenuService.delete_menu(menu)

        return Response(status=status.HTTP_204_NO_CONTENT)
