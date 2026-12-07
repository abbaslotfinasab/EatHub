from dataclasses import dataclass


@dataclass(frozen=True)
class OrderActualConsumptionRequirementRead:
    requirement_id: int
    order_item_id: int
    menu_item_name: str
    ingredient_id: int
    ingredient_name: str
    standard_quantity: str
    actual_quantity: str
    unit: str
    has_actual_record: bool


@dataclass(frozen=True)
class OrderActualConsumptionReadResult:
    order_id: int
    requirements: tuple[OrderActualConsumptionRequirementRead, ...]
