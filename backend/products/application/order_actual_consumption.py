from dataclasses import dataclass
from datetime import datetime
from uuid import UUID


@dataclass(frozen=True)
class OrderActualConsumptionLineInput:
    requirement_id: int
    quantity: str
    unit: str | None


@dataclass(frozen=True)
class OrderActualConsumptionInput:
    business_id: int
    order_id: int
    actor_id: int
    idempotency_key: UUID
    lines: tuple[OrderActualConsumptionLineInput, ...]


@dataclass(frozen=True)
class OrderActualConsumptionLineResult:
    requirement_id: int
    order_item_id: int
    ingredient_id: int
    actual_quantity: str
    unit: str
    movement_id: int | None


@dataclass(frozen=True)
class OrderActualConsumptionResult:
    id: int
    order_id: int
    idempotency_key: UUID
    created_at: datetime
    inventory_operation_id: int | None
    lines: tuple[OrderActualConsumptionLineResult, ...]
