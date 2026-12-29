"""Confirmation-gated restaurant-side order creation capability."""
from __future__ import annotations

from uuid import UUID

from capabilities.registry import CapabilityDefinition, CapabilityRegistry
from capabilities.types import (
    ActorType, Availability, CapabilityError, ConfirmationMode, Effect,
    IdempotencyMode, Risk, TenantMode,
)
from products import bootstrap
from products.models import Customer, Order


INPUT_SCHEMA = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "type": "object",
    "additionalProperties": False,
    "required": ["idempotency_key", "order_type", "items"],
    "properties": {
        "idempotency_key": {"type": "string", "format": "uuid"},
        "customer_id": {"type": ["integer", "null"], "minimum": 1},
        "table": {"type": ["integer", "null"], "minimum": 1},
        "order_type": {"type": "string", "enum": ["dine_in", "takeaway", "delivery"]},
        "notes": {"type": ["string", "null"], "maxLength": 2000},
        "items": {
            "type": "array", "minItems": 1, "maxItems": 100,
            "items": {
                "type": "object", "additionalProperties": False,
                "required": ["menu_item_id", "quantity"],
                "properties": {
                    "menu_item_id": {"type": "integer", "minimum": 1},
                    "quantity": {"type": "integer", "minimum": 1, "maximum": 1000},
                    "notes": {"type": ["string", "null"], "maxLength": 1000},
                },
            },
        },
    },
}
OUTPUT_SCHEMA = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "type": "object", "additionalProperties": False,
    "required": ["id", "status"],
    "properties": {
        "id": {"type": "integer", "minimum": 1},
        "status": {"type": "string", "enum": ["pending"]},
    },
}


def _trusted_ids(context) -> tuple[int, int]:
    business_id, actor_id = context.tenant.business_id, context.actor.actor_id
    if (
        not isinstance(business_id, str) or not business_id.isascii()
        or not business_id.isdecimal() or int(business_id) < 1
        or not isinstance(actor_id, str) or not actor_id.isascii()
        or not actor_id.isdecimal() or int(actor_id) < 1
    ):
        raise CapabilityError("TENANT_CONTEXT_INVALID", "A verified restaurant membership is required.")
    if "orders.create" not in context.actor.permissions:
        raise CapabilityError("PERMISSION_DENIED", "The current member cannot create restaurant orders.")
    if not context.idempotency_key:
        raise CapabilityError("IDEMPOTENCY_KEY_REQUIRED", "A verified idempotency key is required.")
    return int(business_id), int(actor_id)


def build_restaurant_member_order_create_capability(*, create_order=None) -> CapabilityDefinition:
    """Build an owner/member order-creation capability using canonical application logic."""
    create = create_order or bootstrap.create_order

    def validate(payload, context):
        _trusted_ids(context)
        try:
            supplied_key = str(UUID(payload["idempotency_key"]))
        except (ValueError, TypeError, KeyError, AttributeError) as exc:
            raise CapabilityError("ORDER_INPUT_INVALID", "A valid order idempotency key is required.") from exc
        if supplied_key != context.idempotency_key:
            raise CapabilityError("IDEMPOTENCY_KEY_MISMATCH", "The order key must match the confirmed operation key.")
        if len(payload["items"]) > 100:
            raise CapabilityError("ORDER_INPUT_INVALID", "The order contains too many items.")

    def handler(payload, context):
        business_id, actor_id = _trusted_ids(context)
        customer = None
        customer_id = payload.get("customer_id")
        if customer_id is not None:
            customer = Customer.objects.filter(pk=customer_id, business_id=business_id).first()
            if customer is None:
                raise CapabilityError("CUSTOMER_NOT_FOUND", "The customer is unavailable in this restaurant.")
        validated_data = {
            "idempotency_key": payload["idempotency_key"],
            "customer": customer,
            "table": payload.get("table"),
            "order_type": payload["order_type"],
            "notes": payload.get("notes"),
            "items": [
                {
                    "menu_item_id": item["menu_item_id"],
                    "quantity": item["quantity"],
                    "notes": item.get("notes"),
                }
                for item in payload["items"]
            ],
        }
        try:
            order_id = create(
                business_id=business_id,
                actor_id=actor_id,
                validated_data=validated_data,
            )
        except Exception as exc:
            # Do not leak ORM, customer, or cross-tenant existence details to the model.
            from rest_framework.exceptions import ValidationError
            if isinstance(exc, ValidationError):
                raise CapabilityError("ORDER_INPUT_INVALID", "The order could not be created with the supplied items.") from exc
            raise
        return {"id": order_id, "status": Order.Status.PENDING}

    return CapabilityDefinition(
        capability_id="orders.create_for_business",
        version="1.0.0",
        summary="Create an order for this restaurant",
        description=(
            "Create a restaurant-side order using the authenticated business context. "
            "Menu items and optional customer must belong to that business. "
            "EatHub confirmation is required before the order is created."
        ),
        input_schema=INPUT_SCHEMA,
        output_schema=OUTPUT_SCHEMA,
        handler=handler,
        allowed_actor_types=frozenset({ActorType.RESTAURANT_MEMBER}),
        tenant_mode=TenantMode.REQUIRED,
        effect=Effect.WRITE,
        risk=Risk.HIGH,
        required_scopes=frozenset({"orders.create"}),
        confirmation=ConfirmationMode.EXPLICIT_USER,
        idempotency=IdempotencyMode.REQUIRED,
        data_classification="confidential",
        allowed_disclosure_purposes=frozenset({"restaurant_order_management"}),
        rate_limit_class="restaurant_order_mutation",
        availability=Availability.CONFIRMATION_ONLY,
        preflight_handler=validate,
    )


def build_restaurant_member_order_create_registry(*, create_order=None) -> CapabilityRegistry:
    registry = CapabilityRegistry()
    registry.register(build_restaurant_member_order_create_capability(create_order=create_order))
    return registry
