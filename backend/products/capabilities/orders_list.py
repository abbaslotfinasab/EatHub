"""Restaurant-member order listing capability with a narrow privacy projection."""
from __future__ import annotations

from datetime import datetime
from typing import Any, Callable, Mapping

from capabilities.registry import CapabilityDefinition, CapabilityRegistry
from capabilities.types import (
    ActorType,
    Availability,
    Effect,
    Risk,
    TenantMode,
)


INPUT_SCHEMA = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "type": "object",
    "additionalProperties": False,
    "properties": {
        "limit": {"type": "integer", "minimum": 1, "maximum": 20, "default": 20},
        "offset": {"type": "integer", "minimum": 0, "maximum": 10000, "default": 0},
    },
}

OUTPUT_SCHEMA = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "type": "object",
    "additionalProperties": False,
    "required": ["count", "results", "limit", "offset", "has_more", "next_offset"],
    "properties": {
        "count": {"type": "integer", "minimum": 0},
        "limit": {"type": "integer", "minimum": 1, "maximum": 20},
        "offset": {"type": "integer", "minimum": 0, "maximum": 10000},
        "has_more": {"type": "boolean"},
        "next_offset": {"type": ["integer", "null"], "minimum": 0},
        "results": {
            "type": "array",
            "maxItems": 20,
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": [
                    "id", "order_type", "currency", "status", "created_at",
                    "updated_at", "item_count", "items", "items_truncated",
                ],
                "properties": {
                    "id": {"type": "integer", "minimum": 1},
                    "order_type": {"type": "string"},
                    "currency": {"type": ["string", "null"], "pattern": "^[A-Z]{3}$"},
                    "status": {"type": "string"},
                    "created_at": {"type": "string", "format": "date-time"},
                    "updated_at": {"type": "string", "format": "date-time"},
                    "item_count": {"type": "integer", "minimum": 0},
                    "items_truncated": {"type": "boolean"},
                    "items": {
                        "type": "array",
                        "maxItems": 10,
                        "items": {
                            "type": "object",
                            "additionalProperties": False,
                            "required": ["name", "quantity"],
                            "properties": {
                                "name": {"type": "string", "maxLength": 120},
                                "quantity": {"type": "integer", "minimum": 0},
                            },
                        },
                    },
                },
            },
        },
    },
}


def _isoformat(value: datetime) -> str:
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("Order timestamps must be timezone-aware.")
    return value.isoformat()


def build_restaurant_orders_list_capability(
    *,
    reader: Callable[..., Any] | None = None,
) -> CapabilityDefinition:
    """Build orders.list; tenant and permissions are taken only from trusted context."""
    if reader is None:
        from products.bootstrap import list_orders_read
        reader = list_orders_read

    def handler(payload: Mapping[str, Any], context: Any) -> Mapping[str, Any]:
        business_id = context.tenant.business_id
        if (
            not isinstance(business_id, str)
            or not business_id.isascii()
            or not business_id.isdecimal()
            or int(business_id) < 1
        ):
            from capabilities.types import CapabilityError
            raise CapabilityError(
                "TENANT_CONTEXT_INVALID",
                "A verified restaurant context is required.",
            )

        limit = payload.get("limit", 20)
        offset = payload.get("offset", 0)
        page = reader(
            business_id=int(business_id),
            filters={},
            ordering="-created_at",
            offset=offset,
            limit=limit,
        )
        results = []
        for order in page.results:
            # Deliberately project only operational identifiers and item labels.
            # Customer identity/contact, notes, prices, payment and inventory
            # metadata on the underlying DTO are never serialized.
            all_items = tuple(order.items)
            visible_items = all_items[:10]
            items = [
                {"name": item.menu_item_name, "quantity": item.quantity}
                for item in visible_items
            ]
            results.append({
                "id": order.id,
                "order_type": order.order_type,
                "currency": order.currency,
                "status": order.status,
                "created_at": _isoformat(order.created_at),
                "updated_at": _isoformat(order.updated_at),
                "item_count": len(all_items),
                "items_truncated": len(all_items) > len(visible_items),
                "items": items,
            })

        has_more = offset + len(results) < page.count
        return {
            "count": page.count,
            "results": results,
            "limit": limit,
            "offset": offset,
            "has_more": has_more,
            "next_offset": offset + limit if has_more else None,
        }

    return CapabilityDefinition(
        capability_id="orders.list",
        version="1.0.0",
        summary="List restaurant orders",
        description=(
            "List recent orders for the restaurant selected by the authenticated "
            "member. Returns operational order status and a bounded item summary only."
        ),
        input_schema=INPUT_SCHEMA,
        output_schema=OUTPUT_SCHEMA,
        handler=handler,
        allowed_actor_types=frozenset({ActorType.RESTAURANT_MEMBER}),
        tenant_mode=TenantMode.REQUIRED,
        effect=Effect.READ,
        risk=Risk.LOW,
        required_scopes=frozenset({"orders.view"}),
        allowed_disclosure_purposes=frozenset({"restaurant_service", "restaurant_order_management"}),
        data_classification="business_confidential",
        rate_limit_class="restaurant_orders_list",
        availability=Availability.IMPLEMENTED,
    )


def build_restaurant_member_orders_capability_registry(
    *,
    reader: Callable[..., Any] | None = None,
) -> CapabilityRegistry:
    """Return a separate explicit registry for restaurant-member order reads."""
    registry = CapabilityRegistry()
    registry.register(build_restaurant_orders_list_capability(reader=reader))
    return registry
