"""Tenant-scoped Django adapter for actual order-consumption reads."""

from django.db.models import Sum

from products.application.order_actual_consumption_read import (
    OrderActualConsumptionReadResult,
    OrderActualConsumptionRequirementRead,
)
from products.models import (
    Order,
    OrderInventoryConsumptionLine,
    OrderItemIngredientRequirement,
)
from products.services.order_inventory_service import OrderInventoryService


class DjangoOrderActualConsumptionReadRepository:
    """Map order requirements and consumption aggregates to scalar read DTOs."""

    def get_for_order(
        self, business_id: int, order_id: int
    ) -> OrderActualConsumptionReadResult | None:
        order = Order.objects.filter(
            business_id=business_id,
            pk=order_id,
        ).only("pk").first()
        if order is None:
            return None

        requirements = tuple(
            OrderItemIngredientRequirement.objects.filter(
                snapshot__business_id=business_id,
                snapshot__order_id=order.pk,
                snapshot__order__business_id=business_id,
            )
            .select_related("snapshot__order_item")
            .order_by("snapshot__order_item_id", "pk")
        )
        if not requirements:
            return OrderActualConsumptionReadResult(
                order_id=order.pk,
                requirements=(),
            )

        ingredient_ids = sorted({item.ingredient_id for item in requirements})
        ingredient_rows = OrderInventoryService.resolve_requirement_ingredients(
            business_id=business_id,
            ingredient_ids=ingredient_ids,
        )
        ingredients = {ingredient.id: ingredient for ingredient in ingredient_rows}

        requirement_ids = [item.pk for item in requirements]
        actual_totals = {
            row["requirement_id"]: row["total"] or 0
            for row in OrderInventoryConsumptionLine.objects.filter(
                consumption__business_id=business_id,
                consumption__order_id=order.pk,
                requirement_id__in=requirement_ids,
            )
            .values("requirement_id")
            .annotate(total=Sum("actual_quantity"))
        }

        return OrderActualConsumptionReadResult(
            order_id=order.pk,
            requirements=tuple(
                OrderActualConsumptionRequirementRead(
                    requirement_id=item.pk,
                    order_item_id=item.snapshot.order_item_id,
                    menu_item_name=item.snapshot.order_item.menu_item_name,
                    ingredient_id=item.ingredient_id,
                    ingredient_name=ingredients[item.ingredient_id].name,
                    standard_quantity=format(item.standard_quantity, "f"),
                    actual_quantity=format(actual_totals.get(item.pk, 0), "f"),
                    unit=item.unit,
                    has_actual_record=item.pk in actual_totals,
                )
                for item in requirements
            ),
        )
