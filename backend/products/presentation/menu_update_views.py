from django.db import IntegrityError
from django.http import Http404
from rest_framework.exceptions import ValidationError
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from accounts.views import ExplicitApplicationTenantAPIView
from products.application.update_menu import (
    MenuUpdateProductUnavailable,
    MenuUpdateRecipeUnavailable,
)
from products.bootstrap import (
    get_menu_for_business,
    get_menu_with_items_for_business,
    update_menu,
)
from products.serializers.menu_serializer import (
    MenuSerializer,
    UpdateMenuSerializer,
)


class MenuUpdateAPIView(ExplicitApplicationTenantAPIView):
    permission_classes = [IsAuthenticated]

    def patch(self, request, pk):
        menu = get_menu_for_business(business_id=request.business_id, menu_id=pk)
        if menu is None:
            raise Http404

        serializer = UpdateMenuSerializer(menu, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)

        try:
            menu_id = update_menu(
                business_id=request.business_id,
                menu_id=pk,
                validated_data=serializer.validated_data,
            )
            if menu_id is None:
                raise Http404

            menu = get_menu_with_items_for_business(
                business_id=request.business_id,
                menu_id=menu_id,
            )
        except MenuUpdateProductUnavailable:
            raise ValidationError({
                "product_id": "Select an active product belonging to this business."
            }) from None
        except MenuUpdateRecipeUnavailable:
            raise ValidationError({
                "recipe_id": "Selected recipe is not available in this business."
            }) from None
        except IntegrityError as error:
            raise ValidationError({
                "recipe_id": "A recipe can only be assigned to one menu item."
            }) from error

        return Response(MenuSerializer(menu).data)
