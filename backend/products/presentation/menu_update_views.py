from django.db import IntegrityError
from django.http import Http404
from rest_framework import status
from rest_framework.exceptions import ValidationError
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from accounts.views import ExplicitApplicationTenantAPIView
from products.infrastructure.django.menu_write_repository import DjangoMenuWriteRepository
from products.serializers.menu_serializer import MenuSerializer, UpdateMenuSerializer
from products.services.menu_service import MenuService


class MenuUpdateAPIView(ExplicitApplicationTenantAPIView):
    permission_classes = [IsAuthenticated]

    def patch(self, request, pk):
        repository = DjangoMenuWriteRepository()
        menu = repository.get_menu_for_business(request.business_id, pk)
        if menu is None:
            raise Http404

        serializer = UpdateMenuSerializer(menu, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)

        try:
            menu = MenuService.update_menu(menu, serializer.validated_data)
            menu = repository.get_menu_with_items_for_business(
                request.business_id, menu.pk,
            )
        except IntegrityError as error:
            raise ValidationError({
                "recipe_id": "A recipe can only be assigned to one menu item."
            }) from error

        return Response(MenuSerializer(menu).data)
