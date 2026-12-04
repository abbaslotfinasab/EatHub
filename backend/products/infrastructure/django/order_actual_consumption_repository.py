"""Django adapter for the actual order-consumption application port."""

from products.application.order_actual_consumption import (
    OrderActualConsumptionLineResult,
    OrderActualConsumptionResult,
)
from products.services.order_inventory_service import OrderInventoryService


class DjangoOrderActualConsumptionRepository:
    """Adapt the existing inventory workflow to an ORM-free result DTO."""

    def record(self, data):
        event = OrderInventoryService.record_consumption(
            business_id=data.business_id,
            order_id=data.order_id,
            actor_id=data.actor_id,
            idempotency_key=data.idempotency_key,
            lines=[
                {
                    "requirement_id": line.requirement_id,
                    "quantity": line.quantity,
                    **({"unit": line.unit} if line.unit is not None else {}),
                }
                for line in data.lines
            ],
        )
        lines = tuple(
            OrderActualConsumptionLineResult(
                requirement_id=line.requirement_id,
                order_item_id=line.requirement.snapshot.order_item_id,
                ingredient_id=line.requirement.ingredient_id,
                actual_quantity=str(line.actual_quantity),
                unit=line.unit,
                movement_id=line.inventory_movement_id,
            )
            for line in event.lines.select_related(
                "requirement__snapshot__order_item",
                "requirement__ingredient",
                "inventory_movement",
            ).order_by("pk")
        )
        return OrderActualConsumptionResult(
            id=event.pk,
            order_id=event.order_id,
            idempotency_key=event.idempotency_key,
            created_at=event.created_at,
            inventory_operation_id=event.inventory_operation_id,
            lines=lines,
        )
