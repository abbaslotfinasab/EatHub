"""Confirmed, tenant-scoped actual inventory consumption for restaurant orders."""
from __future__ import annotations

from uuid import UUID

from rest_framework.exceptions import ValidationError

from capabilities.registry import CapabilityDefinition, CapabilityRegistry
from capabilities.types import (
    ActorType, Availability, CapabilityError, ConfirmationMode, Effect,
    IdempotencyMode, Risk, TenantMode,
)
from inventory.application.exceptions import OperationConflict, ResourceNotFound
from products import bootstrap
from products.application.order_actual_consumption import (
    OrderActualConsumptionInput,
    OrderActualConsumptionLineInput,
)
from products.models import Order, OrderItemIngredientRequirement


_QUANTITY_PATTERN = r"^(?:0|[1-9][0-9]{0,23})(?:\.[0-9]{1,12})?$"
_UNITS = ("kg", "g", "l", "ml", "pc", "pk")

INPUT_SCHEMA = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "type": "object",
    "additionalProperties": False,
    "required": ["order_id", "idempotency_key", "lines"],
    "properties": {
        "order_id": {"type": "integer", "minimum": 1},
        "idempotency_key": {"type": "string", "format": "uuid"},
        "lines": {
            "type": "array", "minItems": 1, "maxItems": 100,
            "items": {
                "type": "object", "additionalProperties": False,
                "required": ["requirement_id", "quantity"],
                "properties": {
                    "requirement_id": {"type": "integer", "minimum": 1},
                    "quantity": {"type": "string", "pattern": _QUANTITY_PATTERN, "maxLength": 37},
                    "unit": {"type": "string", "enum": list(_UNITS)},
                },
            },
        },
    },
}
OUTPUT_SCHEMA = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "type": "object",
    "additionalProperties": False,
    "required": ["id", "order_id", "line_count", "inventory_operation_id"],
    "properties": {
        "id": {"type": "integer", "minimum": 1},
        "order_id": {"type": "integer", "minimum": 1},
        "line_count": {"type": "integer", "minimum": 1, "maximum": 100},
        "inventory_operation_id": {"type": ["integer", "null"], "minimum": 1},
    },
}


def _trusted_context(context) -> tuple[int, int, UUID]:
    business_id, actor_id = context.tenant.business_id, context.actor.actor_id
    if (
        not isinstance(business_id, str) or not business_id.isascii()
        or not business_id.isdecimal() or int(business_id) < 1
        or not isinstance(actor_id, str) or not actor_id.isascii()
        or not actor_id.isdecimal() or int(actor_id) < 1
    ):
        raise CapabilityError("TENANT_CONTEXT_INVALID", "A verified restaurant membership is required.")
    permissions = context.actor.permissions
    if not {"orders.update", "inventory.order.fulfill"}.issubset(permissions):
        raise CapabilityError("PERMISSION_DENIED", "The current member cannot record actual order consumption.")
    try:
        key = UUID(context.idempotency_key)
    except (ValueError, TypeError, AttributeError):
        raise CapabilityError("IDEMPOTENCY_KEY_REQUIRED", "A verified idempotency key is required.")
    return int(business_id), int(actor_id), key


def _validate(payload, context):
    if not isinstance(payload, dict):
        raise CapabilityError("ORDER_CONSUMPTION_INPUT_INVALID", "Provide an order and one or more actual-consumption lines.")
    business_id, _actor_id, key = _trusted_context(context)
    try:
        supplied_key = UUID(payload["idempotency_key"])
    except (ValueError, TypeError, KeyError, AttributeError):
        raise CapabilityError("ORDER_CONSUMPTION_INPUT_INVALID", "A valid idempotency key and consumption lines are required.")
    if supplied_key != key:
        raise CapabilityError("IDEMPOTENCY_KEY_MISMATCH", "The consumption key must match the confirmed operation key.")
    if (
        not isinstance(payload, dict)
        or type(payload.get("order_id")) is not int or payload["order_id"] < 1
        or not isinstance(payload.get("lines"), list)
        or not 1 <= len(payload["lines"]) <= 100
    ):
        raise CapabilityError("ORDER_CONSUMPTION_INPUT_INVALID", "Provide an order and one or more actual-consumption lines.")
    order = Order.objects.filter(
        pk=payload["order_id"], business_id=business_id, status=Order.Status.PREPARING,
    ).first()
    if order is None:
        raise CapabilityError("ORDER_NOT_AVAILABLE_FOR_CONSUMPTION", "The order is unavailable or is not preparing.")
    requirement_ids = []
    for line in payload["lines"]:
        if (
            not isinstance(line, dict)
            or not set(line).issubset({"requirement_id", "quantity", "unit"})
            or type(line.get("requirement_id")) is not int or line["requirement_id"] < 1
            or not isinstance(line.get("quantity"), str)
            or not __import__("re").fullmatch(_QUANTITY_PATTERN, line["quantity"])
            or ("unit" in line and line["unit"] not in _UNITS)
        ):
            raise CapabilityError("ORDER_CONSUMPTION_INPUT_INVALID", "One or more actual-consumption lines are invalid.")
        requirement_ids.append(line["requirement_id"])
    if len(requirement_ids) != len(set(requirement_ids)):
        raise CapabilityError("ORDER_CONSUMPTION_INPUT_INVALID", "A requirement can appear only once per request.")
    matching = OrderItemIngredientRequirement.objects.filter(
        pk__in=requirement_ids,
        snapshot__business_id=business_id,
        snapshot__order_id=order.pk,
        snapshot__order__business_id=business_id,
    ).count()
    if matching != len(requirement_ids):
        raise CapabilityError("ORDER_CONSUMPTION_REQUIREMENT_NOT_FOUND", "A requirement is unavailable for this order.")
    return business_id, _actor_id, key


def build_restaurant_member_actual_consumption_capability(*, record_consumption=None):
    record = record_consumption or bootstrap.record_order_actual_consumption

    def validate(payload, context):
        return _validate(payload, context)

    def handler(payload, context):
        business_id, actor_id, key = _validate(payload, context)
        data = OrderActualConsumptionInput(
            business_id=business_id,
            order_id=payload["order_id"],
            actor_id=actor_id,
            idempotency_key=key,
            lines=tuple(
                OrderActualConsumptionLineInput(
                    requirement_id=line["requirement_id"],
                    quantity=line["quantity"],
                    unit=line.get("unit"),
                )
                for line in payload["lines"]
            ),
        )
        try:
            result = record(data=data)
        except ResourceNotFound as exc:
            raise CapabilityError("ORDER_CONSUMPTION_RESOURCE_NOT_FOUND", "An order inventory requirement is unavailable.") from exc
        except OperationConflict as exc:
            raise CapabilityError("ORDER_CONSUMPTION_CONFLICT", "Actual consumption conflicts with the current order or reserved inventory.") from exc
        except ValidationError as exc:
            raise CapabilityError("ORDER_CONSUMPTION_INVALID", "The actual-consumption values could not be recorded.") from exc
        return {
            "id": result.id,
            "order_id": result.order_id,
            "line_count": len(result.lines),
            "inventory_operation_id": result.inventory_operation_id,
        }

    return CapabilityDefinition(
        capability_id="orders.record_actual_consumption",
        version="1.0.0",
        summary="Record actual ingredient consumption for an order",
        description=(
            "Record actual ingredient quantities consumed for an order that is "
            "currently preparing. Requirement IDs must belong to the authenticated "
            "restaurant and order. The immutable recipe snapshot and reservation "
            "limits are enforced by EatHub. Explicit confirmation is required."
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


def build_restaurant_member_actual_consumption_registry(*, record_consumption=None):
    registry = CapabilityRegistry()
    registry.register(
        build_restaurant_member_actual_consumption_capability(
            record_consumption=record_consumption,
        )
    )
    return registry
