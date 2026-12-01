from django.db import IntegrityError
from django.http import Http404
from rest_framework.exceptions import ValidationError
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from accounts.views import ExplicitApplicationTenantAPIView
from products.application.update_menu_item import UpdateMenuItem
from products.serializers.menu_serializer import (
    MenuItemSerializer,
    MenuItemUpdateSerializer,
)


class MenuItemUpdateAPIView(ExplicitApplicationTenantAPIView):
    permission_classes = [IsAuthenticated]

    def patch(self, request, pk):
        serializer = MenuItemUpdateSerializer(
            data=request.data,
            partial=True,
        )
        serializer.is_valid(raise_exception=True)

        try:
            item = UpdateMenuItem().execute(
                business_id=request.business_id,
                item_id=pk,
                validated_data=serializer.validated_data,
            )
        except IntegrityError as error:
            raise ValidationError({
                "recipe_id": "A recipe can only be assigned to one menu item."
            }) from error

        if item is None:
            raise Http404

        return Response(MenuItemSerializer(item).data)
