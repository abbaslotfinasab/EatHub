from django.db import IntegrityError
from rest_framework import status
from rest_framework.exceptions import ValidationError
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from accounts.views import ExplicitApplicationTenantAPIView
from products.application.create_menu import MenuProductUnavailable, MenuRecipeUnavailable
from products.bootstrap import create_menu
from products.infrastructure.django.menu_write_repository import DjangoMenuWriteRepository
from products.serializers.menu_serializer import CreateMenuWithItemsSerializer, MenuSerializer


class MenuCreateAPIView(ExplicitApplicationTenantAPIView):
    permission_classes = [IsAuthenticated]

    def post(self, request):
        serializer = CreateMenuWithItemsSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        try:
            menu_id = create_menu(
                business_id=request.business_id,
                validated_data=serializer.validated_data,
            )
            menu = DjangoMenuWriteRepository().get_menu_with_items_for_business(
                request.business_id, menu_id,
            )
        except MenuProductUnavailable:
            raise ValidationError({
                "product_id": "Select an active product belonging to this business."
            }) from None
        except MenuRecipeUnavailable:
            raise ValidationError({
                "recipe_id": "Selected recipe is not available in this business."
            }) from None
        except IntegrityError as error:
            raise ValidationError({
                "recipe_id": "A recipe can only be assigned to one menu item."
            }) from error

        return Response(
            MenuSerializer(menu).data,
            status=status.HTTP_201_CREATED,
        )
