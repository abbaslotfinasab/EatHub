from django.db import IntegrityError
from django.http import Http404
from rest_framework import status
from rest_framework.exceptions import ValidationError
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from accounts.views import ExplicitApplicationTenantAPIView
from products.application.create_menu_item import CreateMenuItem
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
            item = CreateMenuItem().execute(
                business_id=request.business_id,
                menu_id=menu_id,
                validated_data=serializer.validated_data,
            )
        except IntegrityError as error:
            raise ValidationError({
                "recipe_id": "A recipe can only be assigned to one menu item."
            }) from error

        if item is None:
            raise Http404

        return Response(
            MenuItemSerializer(item).data,
            status=status.HTTP_201_CREATED,
        )
