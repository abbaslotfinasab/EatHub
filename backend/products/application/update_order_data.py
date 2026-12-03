from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class UpdateOrderItemData:
    menu_item_id: int
    quantity: int
    notes: str | None = None


@dataclass(frozen=True)
class UpdateOrderData:
    """Immutable, ORM-free representation of a partial order update."""

    changes: tuple[tuple[str, Any], ...]

    @classmethod
    def from_validated_data(cls, validated_data: dict) -> "UpdateOrderData":
        changes = []
        for field, value in validated_data.items():
            if field == "customer":
                value = value.pk if value is not None else None
            elif field == "items":
                value = tuple(
                    UpdateOrderItemData(
                        menu_item_id=item["menu_item_id"],
                        quantity=item["quantity"],
                        notes=item.get("notes"),
                    )
                    for item in value
                )
            changes.append((field, value))
        return cls(changes=tuple(changes))
