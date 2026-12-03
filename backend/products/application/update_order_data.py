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
