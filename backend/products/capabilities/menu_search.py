"""Guest-safe, read-only menu search capability for an authenticated TableSession."""
from __future__ import annotations

from decimal import Decimal

from capabilities.registry import CapabilityDefinition, CapabilityRegistry
from capabilities.types import (
    ActorType,
    Availability,
    Effect,
    Risk,
    TenantMode,
)
from products.infrastructure.django.menu_read_repository import DjangoMenuReadRepository


INPUT_SCHEMA = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "type": "object",
    "additionalProperties": False,
    "properties": {
        "query": {"type": "string", "maxLength": 100, "default": ""},
        "category": {"type": "string", "maxLength": 80, "default": ""},
        "limit": {"type": "integer", "minimum": 1, "maximum": 20, "default": 10},
        "offset": {"type": "integer", "minimum": 0, "maximum": 1000, "default": 0},
    },
}
OUTPUT_SCHEMA = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "type": "object",
    "additionalProperties": False,
    "required": ["items", "has_more", "next_offset"],
    "properties": {
        "items": {
            "type": "array",
            "maxItems": 20,
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["id", "menu_id", "menu_name", "category", "name", "price"],
                "properties": {
                    "id": {"type": "integer", "minimum": 1},
                    "menu_id": {"type": "integer", "minimum": 1},
                    "menu_name": {"type": "string"},
                    "category": {"type": "string"},
                    "name": {"type": "string"},
                    "description": {"type": ["string", "null"]},
                    "price": {"type": "string", "pattern": "^[0-9]+\\.[0-9]{2}$"},
                    "image_url": {"type": ["string", "null"]},
                },
            },
        },
        "has_more": {"type": "boolean"},
        "next_offset": {"type": ["integer", "null"], "minimum": 0},
    },
}


def build_guest_menu_search_capability(*, repository=None) -> CapabilityDefinition:
    """Build the canonical capability; repository injection keeps tests deterministic."""
    read_repository = repository or DjangoMenuReadRepository()

    def handler(payload, context):
        business_id = context.tenant.business_id
        if not isinstance(business_id, str) or not business_id.isdecimal() or int(business_id) < 1:
            from capabilities.types import CapabilityError
            raise CapabilityError("TENANT_CONTEXT_INVALID", "A valid restaurant context is required.")

        limit = payload.get("limit", 10)
        offset = payload.get("offset", 0)
        rows = read_repository.search_table_session_menu_items(
            business_id=int(business_id),
            query=payload.get("query", "").strip(),
            category=payload.get("category", "").strip(),
            offset=offset,
            limit=limit,
        )
        has_more = len(rows) > limit
        visible = rows[:limit]
        return {
            "items": [
                {
                    "id": item.id,
                    "menu_id": item.menu_id,
                    "menu_name": item.menu_name,
                    "category": item.category,
                    "name": item.name,
                    "description": item.description,
                    "price": format(Decimal(item.price), ".2f"),
                    "image_url": item.image_url,
                }
                for item in visible
            ],
            "has_more": has_more,
            "next_offset": offset + limit if has_more else None,
        }

    return CapabilityDefinition(
        capability_id="menu.search_items",
        version="1.0.0",
        summary="Search the current restaurant menu",
        description="Search available menu items for the restaurant bound to the verified table session.",
        input_schema=INPUT_SCHEMA,
        output_schema=OUTPUT_SCHEMA,
        handler=handler,
        allowed_actor_types=frozenset({ActorType.ANONYMOUS_CUSTOMER, ActorType.CUSTOMER}),
        tenant_mode=TenantMode.TABLE_SESSION,
        effect=Effect.READ,
        risk=Risk.LOW,
        allowed_disclosure_purposes=frozenset({"customer_menu_browsing", "customer_cart_management"}),
        rate_limit_class="guest_menu_search",
        availability=Availability.IMPLEMENTED,
    )


def build_guest_menu_capability_registry(*, repository=None) -> CapabilityRegistry:
    """Return an explicit registry containing only the implemented guest menu read."""
    registry = CapabilityRegistry()
    registry.register(build_guest_menu_search_capability(repository=repository))
    return registry
