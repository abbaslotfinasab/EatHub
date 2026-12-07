from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal


@dataclass(frozen=True)
class MenuItemReadDTO:
    id: int
    business_id: int
    name: str
    description: str | None
    price: Decimal
    image_url: str | None
    is_available: bool
    product_id: int | None
    recipe_id: int | None


@dataclass(frozen=True)
class MenuReadDTO:
    id: int
    business_id: int
    name: str
    category: str
    description: str | None
    sort_order: int
    is_active: bool
    created_at: datetime
    updated_at: datetime
    items: tuple[MenuItemReadDTO, ...]


@dataclass(frozen=True)
class PublicRestaurantReadDTO:
    id: int
    name: str
    slug: str
    description: str | None
    logo: str | None
    address: str | None


@dataclass(frozen=True)
class PublicRestaurantMenuReadDTO:
    restaurant: PublicRestaurantReadDTO
    menus: tuple[MenuReadDTO, ...]


@dataclass(frozen=True)
class PublicRestaurantPageReadDTO:
    count: int
    page: int
    page_size: int
    results: tuple[PublicRestaurantReadDTO, ...]


@dataclass(frozen=True)
class PublicMenuItemReadDTO:
    id: int
    menu_id: int
    menu_name: str
    category: str
    name: str
    description: str | None
    price: Decimal
    image_url: str | None
    is_available: bool


@dataclass(frozen=True)
class PublicMenuItemPageReadDTO:
    restaurant: PublicRestaurantReadDTO
    count: int
    page: int
    page_size: int
    results: tuple[PublicMenuItemReadDTO, ...]
