"""Confirmation-gated, tenant-scoped MCP writes for restaurant menus."""
from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from capabilities.registry import CapabilityDefinition, CapabilityRegistry
from capabilities.types import (
    ActorType, Availability, CapabilityError, ConfirmationMode, Effect,
    IdempotencyMode, Risk, TenantMode,
)

VERSION = "1.0.0"
DISCLOSURE_PURPOSE = "business_menu_management"
RATE_LIMIT_CLASS = "business_menu_mutation"

_MENU_FIELDS = {
    "name": {"type": "string", "minLength": 1, "maxLength": 120},
    "category": {"type": "string", "maxLength": 120},
    "description": {"type": ["string", "null"], "maxLength": 2000},
    "sort_order": {"type": "integer"},
    "is_active": {"type": "boolean"},
}
_ITEM_FIELDS = {
    "product_id": {"type": ["integer", "null"], "minimum": 1},
    "recipe_id": {"type": ["integer", "null"], "minimum": 1},
    "name": {"type": "string", "minLength": 1, "maxLength": 120},
    "description": {"type": ["string", "null"], "maxLength": 2000},
    "price": {"type": "number", "minimum": 0, "maximum": 99999999.99, "multipleOf": 0.01},
    "image_url": {"type": ["string", "null"], "maxLength": 500},
    "is_available": {"type": "boolean"},
}
_MENU_ITEM_UPDATE_FIELDS = {
    **_ITEM_FIELDS,
    "name": {"type": "string", "minLength": 1, "maxLength": 120},
    "price": _ITEM_FIELDS["price"],
}

def _object(properties, required=()):
    return {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "type": "object", "additionalProperties": False,
        "required": list(required), "properties": properties,
    }

def _tenant_and_actor(context, permission: str) -> tuple[int, int]:
    business_id = context.tenant.business_id
    actor_id = context.actor.actor_id
    if (not isinstance(business_id, str) or not business_id.isascii()
            or not business_id.isdecimal() or int(business_id) < 1
            or not isinstance(actor_id, str) or not actor_id.isascii()
            or not actor_id.isdecimal() or int(actor_id) < 1):
        raise CapabilityError("TENANT_CONTEXT_INVALID", "A verified restaurant membership is required.")
    if permission not in context.actor.permissions:
        raise CapabilityError("PERMISSION_DENIED", "The current member cannot perform this menu operation.")
    if not context.idempotency_key:
        raise CapabilityError("IDEMPOTENCY_KEY_REQUIRED", "A verified idempotency key is required.")
    return int(business_id), int(actor_id)

def _preflight(permission):
    def validate(_payload: Mapping[str, Any], context):
        _tenant_and_actor(context, permission)
    return validate

def _register(registry, *, capability_id, summary, description, permission,
              input_schema, handler):
    registry.register(CapabilityDefinition(
        capability_id=capability_id, version=VERSION, summary=summary,
        description=description, input_schema=input_schema,
        output_schema=_object({"status": {"type": "string"}, "id": {"type": ["integer", "null"]}}),
        handler=handler,
        allowed_actor_types=frozenset({ActorType.RESTAURANT_MEMBER}),
        tenant_mode=TenantMode.REQUIRED, effect=Effect.WRITE, risk=Risk.HIGH,
        required_scopes=frozenset({permission}),
        confirmation=ConfirmationMode.EXPLICIT_USER,
        idempotency=IdempotencyMode.REQUIRED, data_classification="private",
        allowed_disclosure_purposes=frozenset({DISCLOSURE_PURPOSE}),
        rate_limit_class=RATE_LIMIT_CLASS,
        availability=Availability.CONFIRMATION_ONLY,
        preflight_handler=_preflight(permission),
    ))

def build_business_menu_mutation_capability_registry() -> CapabilityRegistry:
    from products import bootstrap

    registry = CapabilityRegistry()

    def create_menu(payload, context):
        business_id, _actor_id = _tenant_and_actor(context, "products.create")
        values = dict(payload)
        items = values.pop("items")
        menu_id = bootstrap.create_menu(business_id=business_id, validated_data={**values, "items": items})
        return {"status": "created", "id": menu_id}

    def update_menu(payload, context):
        business_id, _actor_id = _tenant_and_actor(context, "products.update")
        values = dict(payload)
        menu_id = values.pop("menu_id")
        updated_id = bootstrap.update_menu(
            business_id=business_id, menu_id=menu_id, validated_data=values,
        )
        if updated_id is None:
            raise CapabilityError("MENU_NOT_FOUND", "The selected menu is unavailable in this business.")
        return {"status": "updated", "id": updated_id}

    def delete_menu(payload, context):
        business_id, _actor_id = _tenant_and_actor(context, "products.delete")
        menu_id = payload["menu_id"]
        if not bootstrap.delete_menu(business_id=business_id, menu_id=menu_id):
            raise CapabilityError("MENU_NOT_FOUND", "The selected menu is unavailable in this business.")
        return {"status": "deleted", "id": menu_id}

    def create_item(payload, context):
        business_id, _actor_id = _tenant_and_actor(context, "products.create")
        values = dict(payload)
        menu_id = values.pop("menu_id")
        item_id = bootstrap.create_menu_item(
            business_id=business_id, menu_id=menu_id, validated_data=values,
        )
        if item_id is None:
            raise CapabilityError("MENU_NOT_FOUND", "The selected menu is unavailable in this business.")
        return {"status": "created", "id": item_id}

    def update_item(payload, context):
        business_id, _actor_id = _tenant_and_actor(context, "products.update")
        values = dict(payload)
        item_id = values.pop("item_id")
        updated_id = bootstrap.update_menu_item(
            business_id=business_id, item_id=item_id, validated_data=values,
        )
        if updated_id is None:
            raise CapabilityError("MENU_ITEM_NOT_FOUND", "The selected menu item is unavailable in this business.")
        return {"status": "updated", "id": updated_id}

    def delete_item(payload, context):
        business_id, _actor_id = _tenant_and_actor(context, "products.delete")
        item_id = payload["item_id"]
        if not bootstrap.delete_menu_item(business_id=business_id, item_id=item_id):
            raise CapabilityError("MENU_ITEM_NOT_FOUND", "The selected menu item is unavailable in this business.")
        return {"status": "deleted", "id": item_id}

    _register(registry, capability_id="menus.create", summary="Create a menu",
        description="Propose a new menu and its initial items for the authenticated business. EatHub confirmation is required before execution.",
        permission="products.create",
        input_schema=_object({**_MENU_FIELDS, "items": {"type": "array", "minItems": 1, "maxItems": 100, "items": _object(_ITEM_FIELDS, ("name", "price"))}}, ("name", "category", "items")),
        handler=create_menu)
    _register(registry, capability_id="menus.update", summary="Update a menu",
        description="Propose changes to a menu in the authenticated business. EatHub confirmation is required before execution.",
        permission="products.update",
        input_schema={**_object({"menu_id": {"type": "integer", "minimum": 1}, **_MENU_FIELDS,
            "items": {"type": "array", "maxItems": 100, "items": {
                "type": "object", "additionalProperties": False,
                "properties": {"id": {"type": "integer", "minimum": 1}, **_MENU_ITEM_UPDATE_FIELDS},
                "oneOf": [
                    {"required": ["id"]},
                    {"required": ["name", "price"], "not": {"required": ["id"]}},
                ],
            }}}, ("menu_id",)), "minProperties": 2},
        handler=update_menu)
    _register(registry, capability_id="menus.delete", summary="Delete a menu",
        description="Propose deletion of a menu in the authenticated business. EatHub confirmation is required before execution.",
        permission="products.delete",
        input_schema=_object({"menu_id": {"type": "integer", "minimum": 1}}, ("menu_id",)),
        handler=delete_menu)
    _register(registry, capability_id="menus.create_item", summary="Create a menu item",
        description="Propose adding an item to a menu in the authenticated business. EatHub confirmation is required before execution.",
        permission="products.create",
        input_schema=_object({"menu_id": {"type": "integer", "minimum": 1}, **_ITEM_FIELDS}, ("menu_id", "name", "price")),
        handler=create_item)
    _register(registry, capability_id="menus.update_item", summary="Update a menu item",
        description="Propose changes to a menu item in the authenticated business. EatHub confirmation is required before execution.",
        permission="products.update",
        input_schema={**_object({"item_id": {"type": "integer", "minimum": 1}, **{
            "product_id": _ITEM_FIELDS["product_id"], "recipe_id": _ITEM_FIELDS["recipe_id"],
            "name": _ITEM_FIELDS["name"], "description": _ITEM_FIELDS["description"],
            "price": _ITEM_FIELDS["price"], "image_url": _ITEM_FIELDS["image_url"],
            "is_available": _ITEM_FIELDS["is_available"],
        }}, ("item_id",)), "minProperties": 2},
        handler=update_item)
    _register(registry, capability_id="menus.delete_item", summary="Delete a menu item",
        description="Propose deletion of a menu item in the authenticated business. EatHub confirmation is required before execution.",
        permission="products.delete",
        input_schema=_object({"item_id": {"type": "integer", "minimum": 1}}, ("item_id",)),
        handler=delete_item)
    return registry
