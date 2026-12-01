from django.db import IntegrityError, transaction
from django.http import Http404
from rest_framework import status

from accounts.views import ExplicitApplicationTenantAPIView
from products.serializers.order_serializer import *
from products.application.create_order import CreateOrder
from rest_framework.views import APIView
from rest_framework.response import Response
from rest_framework.permissions import IsAuthenticated, AllowAny
from rest_framework.exceptions import PermissionDenied, ValidationError
from core.enums import PermissionCode
from inventory.application.exceptions import OperationConflict, ResourceNotFound
from products.serializers.menu_serializer import MenuSerializer, \
    PublicRestaurantSerializer, PublicMenuSerializer, UpdateMenuSerializer
from products.services.menu_service import MenuService
from products.infrastructure.django.menu_read_repository import DjangoMenuReadRepository
from products.infrastructure.django.menu_write_repository import DjangoMenuWriteRepository
from products.models import (
)


FINANCIAL_ROLE_CODES = {"OWNER", "MANAGER", "ACCOUNTANT"}


def _require_permission(request, permission, message):
    if permission not in request.permissions:
        raise PermissionDenied(message)


class MenuUpdateAPIView(ExplicitApplicationTenantAPIView):

    permission_classes = [IsAuthenticated]

    def patch(self, request, pk):
        repository = DjangoMenuWriteRepository()
        menu = repository.get_menu_for_business(request.business_id, pk)
        if menu is None:
            raise Http404

        serializer = UpdateMenuSerializer(
            menu,
            data=request.data,
            partial=True,
        )
        serializer.is_valid(raise_exception=True)

        try:
            menu = MenuService.update_menu(
                menu,
                serializer.validated_data
            )
            menu = repository.get_menu_with_items_for_business(
                request.business_id, menu.pk,
            )
        except IntegrityError as error:
            raise ValidationError({
                "recipe_id": "A recipe can only be assigned to one menu item."
            }) from error

        return Response(MenuSerializer(menu).data)


class MenuDeleteAPIView(ExplicitApplicationTenantAPIView):

    permission_classes = [IsAuthenticated]

    def delete(self, request, pk):
        repository = DjangoMenuWriteRepository()
        menu = repository.get_menu_for_business(request.business_id, pk)
        if menu is None:
            raise Http404

        MenuService.delete_menu(menu)

        return Response(status=status.HTTP_204_NO_CONTENT)



class PublicRestaurantMenuAPIView(APIView):

    permission_classes = [AllowAny]

    def get(self, request, slug):
        repository = DjangoMenuReadRepository()
        business = repository.get_active_business_by_slug(slug)
        if business is None:
            raise Http404

        menus = repository.list_public_for_business(business.id)

        return Response({
            "restaurant":
                PublicRestaurantSerializer(
                    business
                ).data,

            "menus":
                PublicMenuSerializer(
                    menus,
                    many=True
                ).data,
        })




class MenuItemDeleteAPIView(ExplicitApplicationTenantAPIView):
    permission_classes = [IsAuthenticated]

    def delete(self, request, pk):
        item = DjangoMenuWriteRepository().get_menu_item_for_menu_business(
            request.business_id, pk,
        )
        if item is None:
            raise Http404

        MenuService.delete_item(item)

        return Response(status=status.HTTP_204_NO_CONTENT)

class OrderCreateAPIView(ExplicitApplicationTenantAPIView):
    permission_classes = [IsAuthenticated]

    @transaction.atomic
    def post(self, request):
        _require_permission(
            request,
            PermissionCode.ORDERS_CREATE,
            "You do not have permission to create orders.",
        )

        serializer = CreateOrderInputSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)


        order = CreateOrder().execute(
            business_id=request.business_id,
            validated_data=serializer.validated_data,
            user=request.user,
            idempotency_key=serializer.validated_data["idempotency_key"],
        )

        return Response(
            OrderSerializer(order).data,
            status=201
        )



