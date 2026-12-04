from django.http import Http404
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework import status

from accounts.views import ExplicitApplicationTenantAPIView
from core.enums import PermissionCode
from inventory.application.exceptions import OperationConflict, ResourceNotFound
from products.application.order_actual_consumption import (
    OrderActualConsumptionInput,
    OrderActualConsumptionLineInput,
)
from products.bootstrap import record_order_actual_consumption
from products.infrastructure.django.order_read_repository import DjangoOrderReadRepository
from products.serializers.order_serializer import OrderActualConsumptionSerializer
from products.services.order_inventory_service import OrderInventoryService


class OrderActualConsumptionAPIView(ExplicitApplicationTenantAPIView):
    """Record operator-entered actual use using server-resolved tenant context."""

    permission_classes = [IsAuthenticated]

    def get(self, request, order_id):
        if PermissionCode.ORDERS_VIEW not in request.permissions:
            raise PermissionDenied("You do not have permission to view orders.")
        if PermissionCode.INVENTORY_ORDER_FULFILL not in request.permissions:
            raise PermissionDenied("You do not have permission to view order inventory requirements.")

        repository = DjangoOrderReadRepository()
        order = repository.get_for_business(request.business_id, order_id)
        if order is None:
            raise Http404
        requirements = list(
            repository.list_consumption_requirements_for_order(
                request.business_id, order.pk,
            )
        )
        ingredient_ids = {item.ingredient_id for item in requirements}
        ingredients = {}
        if ingredient_ids:
            try:
                ingredient_rows = OrderInventoryService.resolve_requirement_ingredients(
                    business_id=request.business_id,
                    ingredient_ids=sorted(ingredient_ids),
                )
            except ResourceNotFound as error:
                raise Http404("An order requirement was not found in this business.") from error
            ingredients = {ingredient.id: ingredient for ingredient in ingredient_rows}

        actual_totals = repository.summarize_actual_consumption_for_order(
            request.business_id,
            order.pk,
            [item.pk for item in requirements],
        )
        return Response({
            "order_id": order.pk,
            "requirements": [
                {
                    "requirement_id": item.pk,
                    "order_item_id": item.snapshot.order_item_id,
                    "menu_item_name": item.snapshot.order_item.menu_item_name,
                    "ingredient_id": item.ingredient_id,
                    "ingredient_name": ingredients[item.ingredient_id].name,
                    "standard_quantity": format(item.standard_quantity, "f"),
                    "actual_quantity": format(
                        actual_totals.get(item.pk, {}).get("quantity", 0), "f",
                    ),
                    "unit": item.unit,
                    "has_actual_record": item.pk in actual_totals,
                }
                for item in requirements
            ],
        })

    def post(self, request, order_id):
        if PermissionCode.ORDERS_UPDATE not in request.permissions:
            raise PermissionDenied("You do not have permission to update orders.")
        if PermissionCode.INVENTORY_ORDER_FULFILL not in request.permissions:
            raise PermissionDenied("You do not have permission to post inventory consumption.")
        serializer = OrderActualConsumptionSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            result = record_order_actual_consumption(
                data=OrderActualConsumptionInput(
                    business_id=request.business_id,
                    order_id=order_id,
                    actor_id=request.user.pk,
                    idempotency_key=serializer.validated_data["idempotency_key"],
                    lines=tuple(
                        OrderActualConsumptionLineInput(
                            requirement_id=line["requirement_id"],
                            quantity=str(line["quantity"]),
                            unit=line.get("unit"),
                        )
                        for line in serializer.validated_data["lines"]
                    ),
                )
            )
        except ResourceNotFound as error:
            raise Http404("Order consumption resource was not found in this business.") from error
        except OperationConflict:
            raise ValidationError({
                "detail": "Order consumption conflicts with the current inventory state."
            }) from None
        return Response({
            "id": result.id,
            "order_id": result.order_id,
            "idempotency_key": str(result.idempotency_key),
            "created_at": result.created_at,
            "inventory_operation_id": result.inventory_operation_id,
            "lines": [
                {
                    "requirement_id": line.requirement_id,
                    "order_item_id": line.order_item_id,
                    "ingredient_id": line.ingredient_id,
                    "actual_quantity": line.actual_quantity,
                    "unit": line.unit,
                    "movement_id": line.movement_id,
                }
                for line in result.lines
            ],
        }, status=status.HTTP_201_CREATED)
