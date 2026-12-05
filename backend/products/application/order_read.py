from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class OrderListQuery:
    business_id: int
    filters: tuple[tuple[str, str], ...]
    ordering: str
    offset: int
    limit: int


@dataclass(frozen=True)
class OrderReadPage:
    count: int
    results: tuple[Any, ...]


@dataclass(frozen=True)
class OrderDetailQuery:
    business_id: int
    order_id: int
