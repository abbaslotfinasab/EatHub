from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal


@dataclass(frozen=True)
class OrderListQuery:
    business_id: int
    filters: tuple[tuple[str, str], ...]
    ordering: str
    offset: int
    limit: int


@dataclass(frozen=True)
class OrderDetailQuery:
    business_id: int
    order_id: int


@dataclass(frozen=True)
class OrderReadPage:
    count: int
    results: tuple["OrderRead", ...]


@dataclass(frozen=True)
class CustomerAccountRead:
    balance: Decimal


@dataclass(frozen=True)
class CustomerRead:
    id: int
    name: str
    phone: str
    created_at: datetime
    total_orders: int
    total_spent: Decimal
    account: CustomerAccountRead | None


@dataclass(frozen=True)
class BusinessRead:
    id: int
    name: str
    slug: str
    logo_url: str | None
    number: str | None
    address: str


@dataclass(frozen=True)
class OrderItemRead:
    id: int
    order_id: int
    menu_item_id: int | None
    menu_item_name: str
    catalog_product_id: int | None
    catalog_product_name: str | None
    quantity: int
    unit_price: Decimal
    total_price: Decimal
    notes: str | None


@dataclass(frozen=True)
class OrderRead:
    id: int
    customer: CustomerRead | None
    table: int | None
    business: BusinessRead
    order_type: str
    currency: str | None
    status: str
    inventory_tracking_enabled: bool | None
    payment_method: str
    payment_status: str
    subtotal: Decimal
    discount: Decimal
    tax: Decimal
    total_amount: Decimal
    customer_balance: Decimal | None
    notes: str | None
    created_at: datetime
    updated_at: datetime
    items: tuple[OrderItemRead, ...]
