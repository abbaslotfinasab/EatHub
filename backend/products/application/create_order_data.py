from dataclasses import dataclass
from decimal import Decimal


@dataclass(frozen=True)
class CreateOrderItemData:
    menu_item_id: int
    quantity: int
    notes: str | None = None


@dataclass(frozen=True)
class CreateOrderData:
    idempotency_key: str | None
    customer_id: int | None
    table: int | None
    order_type: str
    notes: str | None
    items: tuple[CreateOrderItemData, ...]
    discount: Decimal = Decimal("0")
    tax: Decimal = Decimal("0")
