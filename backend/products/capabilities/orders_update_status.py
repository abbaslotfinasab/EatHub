"""Confirmed, tenant-scoped restaurant-member order status mutation."""
from __future__ import annotations

from capabilities.registry import CapabilityDefinition, CapabilityRegistry
from capabilities.types import (
    ActorType, Availability, CapabilityError, ConfirmationMode, Effect,
    IdempotencyMode, Risk, TenantMode,
)
from products.bootstrap import update_order_status


INPUT_SCHEMA = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "type": "object",
    "additionalProperties": False,
    "required": ["order_id", "status"],
    "properties": {
        "order_id": {"type": "integer", "minimum": 1},
        "status": {
            "type": "string",
            "enum": [
                "confirmed", "preparing", "ready", "completed",
                "cancelled", "failed",
            ],
        },
    },
}
OUTPUT_SCHEMA = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "oneOf": [
        {
            "type": "object",
            "additionalProperties": False,
            "required": ["id", "status"],
            "properties": {
                "id": {"type": "integer", "minimum": 1},
                "status": {
                    "type": "string",
                    "enum": [
                        "pending", "confirmed", "preparing", "ready",
                        "completed", "cancelled", "failed",
                    ],
                },
            },
        },
        {
            "type": "object",
            "additionalProperties": False,
            "required": [
                "status", "capability", "version", "operation",
                "confirmation_url", "expires_at",
            ],
            "properties": {
                "status": {"const": "confirmation_required"},
                "capability": {"const": "orders.update_status"},
                "version": {"const": "1.0.0"},
                "operation": {
                    "type": "object",
                    "additionalProperties": False,
                    "required": ["title", "order_id", "target_status"],
                    "properties": {
                        "title": {"const": "Update order status"},
                        "order_id": {"type": "integer", "minimum": 1},
                        "target_status": {
                            "type": "string",
                            "enum": [
                                "confirmed", "preparing", "ready",
                                "completed", "cancelled", "failed",
                            ],
                        },
                    },
                },
                "confirmation_url": {"type": "string", "format": "uri", "minLength": 1},
                "expires_at": {"type": "string", "format": "date-time"},
            },
        },
    ],
}

_BASE_PERMISSION = "orders.update"
_CANCEL_PERMISSION = "orders.cancel"
_INVENTORY_PERMISSION = "inventory.order.fulfill"
_INVENTORY_SENSITIVE_TARGETS = frozenset({
    "confirmed", "ready", "cancelled", "failed",
})


def build_restaurant_member_order_status_update_capability(
    *, update_status=None,
) -> CapabilityDefinition:
    """Build the single status-only write capability.

    The dispatcher enforces exact-payload user confirmation, mandatory
    idempotency, durable audit and the atomic unit of work. This handler adds
    transition-specific EatHub RBAC checks before delegating to the canonical
    application service. Payment fields are deliberately not accepted.
    """
    update = update_status or update_order_status

    def handler(payload, context):
        business_id = context.tenant.business_id
        actor_id = context.actor.actor_id
        if (
            not isinstance(business_id, str)
            or not business_id.isdecimal()
            or int(business_id) < 1
            or not isinstance(actor_id, str)
            or not actor_id.isdecimal()
            or int(actor_id) < 1
        ):
            raise CapabilityError(
                "TENANT_CONTEXT_INVALID",
                "A verified restaurant membership is required.",
            )

        permissions = context.actor.permissions
        target = payload["status"]
        required = {_BASE_PERMISSION}
        if target == "cancelled":
            required.add(_CANCEL_PERMISSION)
        if target in _INVENTORY_SENSITIVE_TARGETS:
            required.add(_INVENTORY_PERMISSION)
        if not required.issubset(permissions):
            raise CapabilityError(
                "PERMISSION_DENIED",
                "The restaurant member lacks permission for this order transition.",
            )

        result = update(
            business_id=int(business_id),
            order_id=payload["order_id"],
            actor_id=int(actor_id),
            status=target,
        )
        return {"id": result.order_id, "status": result.status}

    return CapabilityDefinition(
        capability_id="orders.update_status",
        version="1.0.0",
        summary="Update a restaurant order status",
        description=(
            "Apply one allowed order lifecycle transition for an order in the "
            "verified restaurant. Requires explicit confirmation. Payment state "
            "and payment method are managed by separate financial operations."
        ),
        input_schema=INPUT_SCHEMA,
        output_schema=OUTPUT_SCHEMA,
        handler=handler,
        allowed_actor_types=frozenset({ActorType.RESTAURANT_MEMBER}),
        tenant_mode=TenantMode.REQUIRED,
        effect=Effect.WRITE,
        risk=Risk.HIGH,
        required_scopes=frozenset({_BASE_PERMISSION}),
        confirmation=ConfirmationMode.EXPLICIT_USER,
        idempotency=IdempotencyMode.REQUIRED,
        data_classification="internal",
        allowed_disclosure_purposes=frozenset({"restaurant_order_management"}),
        rate_limit_class="restaurant_order_mutation",
        # Published only when the EatHub confirmation coordinator is injected;
        # direct dispatcher execution still requires verified OperationEvidence.
        availability=Availability.CONFIRMATION_ONLY,
    )


def build_restaurant_member_order_status_update_registry(
    *, update_status=None,
) -> CapabilityRegistry:
    registry = CapabilityRegistry()
    registry.register(
        build_restaurant_member_order_status_update_capability(
            update_status=update_status,
        )
    )
    return registry
