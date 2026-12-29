"""Confirmed, tenant-scoped restaurant order field updates."""
from __future__ import annotations

from django.http import Http404
from rest_framework.exceptions import ValidationError

from capabilities.registry import CapabilityDefinition, CapabilityRegistry
from capabilities.types import (
    ActorType,
    Availability,
    CapabilityError,
    ConfirmationMode,
    Effect,
    IdempotencyMode,
    Risk,
    TenantMode,
)
from products import bootstrap
from products.models import Order


INPUT_SCHEMA = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "type": "object",
    "additionalProperties": False,
    "minProperties": 2,
    "required": ["order_id"],
    "properties": {
        "order_id": {"type": "integer", "minimum": 1},
        "table": {"type": ["integer", "null"], "minimum": 1},
        "order_type": {"type": "string", "enum": ["dine_in", "takeaway", "delivery"]},
        "notes": {"type": ["string", "null"], "maxLength": 2000},
    },
}
OUTPUT_SCHEMA = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "type": "object",
    "additionalProperties": False,
    "required": ["id", "updated"],
    "properties": {
        "id": {"type": "integer", "minimum": 1},
        "updated": {"type": "boolean", "const": True},
    },
}
_EDITABLE_FIELDS = frozenset({"table", "order_type", "notes"})


def _trusted_ids(context) -> tuple[int, int]:
    business_id = context.tenant.business_id
    actor_id = context.actor.actor_id
    if (
        not isinstance(business_id, str)
        or not business_id.isascii()
        or not business_id.isdecimal()
        or int(business_id) < 1
        or not isinstance(actor_id, str)
        or not actor_id.isascii()
        or not actor_id.isdecimal()
        or int(actor_id) < 1
    ):
        raise CapabilityError(
            "TENANT_CONTEXT_INVALID",
            "A verified restaurant membership is required.",
        )
    if "orders.update" not in context.actor.permissions:
        raise CapabilityError(
            "PERMISSION_DENIED",
            "The current member cannot update restaurant orders.",
        )
    return int(business_id), int(actor_id)


def build_restaurant_member_order_update_capability(*, update_order=None) -> CapabilityDefinition:
    """Build a confirmation-only update for non-financial order fields."""
    update = update_order or bootstrap.update_order

    def validate(payload, context):
        business_id, _actor_id = _trusted_ids(context)
        if (
            not isinstance(payload, dict)
            or type(payload.get("order_id")) is not int
            or payload["order_id"] < 1
            or not (set(payload) - {"order_id"})
            or not set(payload).issubset(_EDITABLE_FIELDS | {"order_id"})
            or (
                "table" in payload
                and payload["table"] is not None
                and (type(payload["table"]) is not int or payload["table"] < 1)
            )
            or (
                "order_type" in payload
                and (
                    not isinstance(payload["order_type"], str)
                    or payload["order_type"] not in {"dine_in", "takeaway", "delivery"}
                )
            )
            or (
                "notes" in payload
                and payload["notes"] is not None
                and (not isinstance(payload["notes"], str) or len(payload["notes"]) > 2000)
            )
        ):
            raise CapabilityError(
                "ORDER_UPDATE_INPUT_INVALID",
                "Provide an order and at least one supported field to update.",
            )
        if not Order.objects.filter(
            pk=payload["order_id"], business_id=business_id,
        ).exists():
            raise CapabilityError(
                "ORDER_NOT_FOUND",
                "The order is unavailable in this restaurant.",
            )

    def handler(payload, context):
        business_id, actor_id = _trusted_ids(context)
        validate(payload, context)
        changes = {field: payload[field] for field in _EDITABLE_FIELDS if field in payload}
        try:
            order_id = update(
                business_id=business_id,
                order_id=payload["order_id"],
                actor_id=actor_id,
                validated_data=changes,
            )
        except Http404 as exc:
            raise CapabilityError(
                "ORDER_NOT_FOUND",
                "The order is unavailable in this restaurant.",
            ) from exc
        except ValidationError as exc:
            raise CapabilityError(
                "ORDER_UPDATE_INVALID",
                "The order could not be updated with the supplied values.",
            ) from exc
        return {"id": order_id, "updated": True}

    return CapabilityDefinition(
        capability_id="orders.update",
        version="1.0.0",
        summary="Update permitted restaurant order fields",
        description=(
            "Update the table, order type, or notes of an order in the authenticated "
            "restaurant. Financial fields, customer changes, line-item changes, "
            "payment state, and order lifecycle status are handled by separate "
            "operations. EatHub confirmation is required before the update."
        ),
        input_schema=INPUT_SCHEMA,
        output_schema=OUTPUT_SCHEMA,
        handler=handler,
        allowed_actor_types=frozenset({ActorType.RESTAURANT_MEMBER}),
        tenant_mode=TenantMode.REQUIRED,
        effect=Effect.WRITE,
        risk=Risk.HIGH,
        required_scopes=frozenset({"orders.update"}),
        confirmation=ConfirmationMode.EXPLICIT_USER,
        idempotency=IdempotencyMode.REQUIRED,
        data_classification="confidential",
        allowed_disclosure_purposes=frozenset({"restaurant_order_management"}),
        rate_limit_class="restaurant_order_mutation",
        availability=Availability.CONFIRMATION_ONLY,
        preflight_handler=validate,
    )


def build_restaurant_member_order_update_registry(*, update_order=None) -> CapabilityRegistry:
    registry = CapabilityRegistry()
    registry.register(
        build_restaurant_member_order_update_capability(update_order=update_order)
    )
    return registry
