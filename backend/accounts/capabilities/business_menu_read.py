"""Tenant-scoped restaurant menu read capabilities for MCP."""
from __future__ import annotations

from decimal import Decimal
from typing import Any, Mapping

from capabilities.registry import CapabilityDefinition, CapabilityRegistry
from capabilities.types import (
    ActorType, Availability, CapabilityError, Effect, IdempotencyMode,
    Risk, TenantMode,
)

VERSION = "1.0.0"
DISCLOSURE_PURPOSE = "business_menu_management"
RATE_LIMIT_CLASS = "business_menu_read"
RBAC_PERMISSION = "products.view"
_PAGE_LIMIT = 100

_LIST_INPUT = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "type": "object", "additionalProperties": False,
    "properties": {},
}
_GET_INPUT = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "type": "object", "additionalProperties": False,
    "required": ["menu_id"],
    "properties": {"menu_id": {"type": "integer", "minimum": 1}},
}
_ITEM = {
    "type": "object", "additionalProperties": False,
    "required": ["id", "name", "description", "price", "is_available"],
    "properties": {
        "id": {"type": "integer", "minimum": 1},
        "name": {"type": "string"},
        "description": {"type": ["string", "null"]},
        "price": {"type": "string", "pattern": "^[0-9]+\\.[0-9]{2}$"},
        "is_available": {"type": "boolean"},
    },
}
_MENU = {
    "type": "object", "additionalProperties": False,
    "required": ["id", "name", "category", "description", "sort_order", "is_active", "items"],
    "properties": {
        "id": {"type": "integer", "minimum": 1},
        "name": {"type": "string"},
        "category": {"type": "string"},
        "description": {"type": ["string", "null"]},
        "sort_order": {"type": "integer"},
        "is_active": {"type": "boolean"},
        "items": {"type": "array", "maxItems": 500, "items": _ITEM},
    },
}
_LIST_OUTPUT = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "type": "object", "additionalProperties": False,
    "required": ["menus"],
    "properties": {"menus": {"type": "array", "maxItems": 500, "items": _MENU}},
}
_GET_OUTPUT = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "type": "object", "additionalProperties": False,
    "required": ["menu"],
    "properties": {"menu": _MENU},
}


def _tenant_business_id(context) -> int:
    value = context.tenant.business_id
    if not isinstance(value, str) or not value.isascii() or not value.isdecimal() or int(value) < 1:
        raise CapabilityError("TENANT_CONTEXT_INVALID", "A verified business context is required.")
    if RBAC_PERMISSION not in context.actor.permissions:
        raise CapabilityError("PERMISSION_DENIED", "The current member cannot view business menus.")
    return int(value)


def _serialize(menu) -> dict[str, Any]:
    return {
        "id": menu.id,
        "name": menu.name,
        "category": menu.category,
        "description": menu.description,
        "sort_order": menu.sort_order,
        "is_active": menu.is_active,
        "items": [
            {
                "id": item.id,
                "name": item.name,
                "description": item.description,
                "price": format(Decimal(item.price), ".2f"),
                "is_available": item.is_available,
            }
            for item in menu.items
        ],
    }


def build_business_menu_read_capability_registry(*, list_use_case=None, get_use_case=None) -> CapabilityRegistry:
    list_service, get_service = list_use_case, get_use_case

    def list_menus(_payload: Mapping[str, Any], context) -> Mapping[str, Any]:
        business_id = _tenant_business_id(context)
        nonlocal list_service
        if list_service is None:
            from products.bootstrap import list_menus as compose_list_menus
            list_service = compose_list_menus
        rows = list_service(business_id=business_id)
        if len(rows) > 500:
            raise CapabilityError("RESULT_LIMIT_EXCEEDED", "The menu collection exceeds the supported result limit.")
        return {"menus": [_serialize(row) for row in rows]}

    def get_menu(payload: Mapping[str, Any], context) -> Mapping[str, Any]:
        business_id = _tenant_business_id(context)
        menu_id = payload["menu_id"]
        nonlocal get_service
        if get_service is None:
            from products.bootstrap import get_menu_read_model
            get_service = get_menu_read_model
        row = get_service(business_id=business_id, menu_id=menu_id)
        if row is None:
            raise CapabilityError("MENU_NOT_FOUND", "The selected menu is unavailable in this business.")
        return {"menu": _serialize(row)}

    registry = CapabilityRegistry()
    common = dict(
        version=VERSION,
        allowed_actor_types=frozenset({ActorType.RESTAURANT_MEMBER}),
        tenant_mode=TenantMode.REQUIRED,
        effect=Effect.READ,
        risk=Risk.LOW,
        idempotency=IdempotencyMode.NOT_APPLICABLE,
        data_classification="private",
        allowed_disclosure_purposes=frozenset({DISCLOSURE_PURPOSE}),
        rate_limit_class=RATE_LIMIT_CLASS,
        availability=Availability.IMPLEMENTED,
    )
    registry.register(CapabilityDefinition(
        capability_id="menus.list",
        summary="List menus in the selected business",
        description="List the selected business's menus and bounded menu-item summaries. Tenant identity is resolved only from trusted context.",
        input_schema=_LIST_INPUT, output_schema=_LIST_OUTPUT, handler=list_menus,
        **common,
    ))
    registry.register(CapabilityDefinition(
        capability_id="menus.get",
        summary="Get a menu in the selected business",
        description="Read one menu and its item summaries, scoped to the authenticated selected business.",
        input_schema=_GET_INPUT, output_schema=_GET_OUTPUT, handler=get_menu,
        **common,
    ))
    return registry
