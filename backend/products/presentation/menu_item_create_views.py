from django.db import IntegrityError
from django.http import Http404
from rest_framework import status
from rest_framework.exceptions import ValidationError
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from accounts.views import ExplicitApplicationTenantAPIView
from products.application.create_menu import (
    MenuProductUnavailable,
    MenuRecipeUnavailable,
)
from products.bootstrap import create_menu_item, get_menu_item_for_business
from products.serializers.menu_serializer import (
    MenuItemCreateSerializer,
    MenuItemSerializer,
)


class MenuItemCreateAPIView(ExplicitApplicationTenantAPIView):
    permission_classes = [IsAuthenticated]

    def post(self, request, menu_id):
        serializer = MenuItemCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        try:
            item_id = create_menu_item(
                business_id=request.business_id,
                menu_id=menu_id,
                validated_data=serializer.validated_data,
            )
        except MenuProductUnavailable as error:
            raise ValidationError({
                "product_id": "Select an active product belonging to this business."
            }) from error
        except MenuRecipeUnavailable as error:
            raise ValidationError({
                "recipe_id": "Selected recipe is not available in this business."
            }) from error
        except IntegrityError as error:
            raise ValidationError({
                "recipe_id": "A recipe can only be assigned to one menu item."
            }) from error

        if item_id is None:
            raise Http404

        item = get_menu_item_for_business(
            business_id=request.business_id,
            item_id=item_id,
        )
        return Response(
            MenuItemSerializer(item).data,
            status=status.HTTP_201_CREATED,
        )
