from django.db import IntegrityError
from rest_framework import status
from rest_framework.exceptions import ValidationError
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from accounts.views import ExplicitApplicationTenantAPIView
from products.application.create_menu import CreateMenu
from products.infrastructure.django.menu_write_repository import DjangoMenuWriteRepository
from products.serializers.menu_serializer import CreateMenuWithItemsSerializer, MenuSerializer


class MenuCreateAPIView(ExplicitApplicationTenantAPIView):
    permission_classes = [IsAuthenticated]

    def post(self, request):
        serializer = CreateMenuWithItemsSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        try:
            menu = CreateMenu().execute(
                business_id=request.business_id,
                validated_data=serializer.validated_data,
            )
            menu = DjangoMenuWriteRepository().get_menu_with_items_for_business(
                request.business_id, menu.pk,
            )
        except IntegrityError as error:
            raise ValidationError({
                "recipe_id": "A recipe can only be assigned to one menu item."
            }) from error

        return Response(
            MenuSerializer(menu).data,
            status=status.HTTP_201_CREATED,
        )
