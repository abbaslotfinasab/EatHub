"""Dedicated confirmed cancellation for unpaid restaurant orders."""
from __future__ import annotations

from capabilities.registry import CapabilityDefinition, CapabilityRegistry
from capabilities.types import (
    ActorType, Availability, CapabilityError, ConfirmationMode, Effect,
    IdempotencyMode, Risk, TenantMode,
)
from products.bootstrap import get_order_detail_read, update_order_status


INPUT_SCHEMA = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "type": "object",
    "additionalProperties": False,
    "required": ["order_id"],
    "properties": {
        "order_id": {"type": "integer", "minimum": 1},
    },
}
OUTPUT_SCHEMA = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "type": "object",
    "additionalProperties": False,
    "required": ["id", "status"],
    "properties": {
        "id": {"type": "integer", "minimum": 1},
        "status": {"type": "string", "const": "cancelled"},
    },
}

_CANCEL_PERMISSION = "orders.cancel"
_INVENTORY_PERMISSION = "inventory.order.fulfill"


def build_restaurant_member_order_cancel_capability(
    *, cancel_order=None, get_order=None,
) -> CapabilityDefinition:
    """Build a tenant-scoped cancellation capability with unpaid-only preflight.

    The read preflight avoids asking for confirmation on an order that is
    already paid or outside the cancellable lifecycle. The domain service
    revalidates state at execution time, so changes after preflight cannot
    bypass the financial invariant.
    """
    update = cancel_order or update_order_status
    read = get_order or get_order_detail_read

    def validate_request(payload, context):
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

        if not {_CANCEL_PERMISSION, _INVENTORY_PERMISSION}.issubset(
            context.actor.permissions
        ):
            raise CapabilityError(
                "PERMISSION_DENIED",
                "The restaurant member lacks permission to cancel orders and release inventory.",
            )

        order = read(
            business_id=int(business_id),
            order_id=payload["order_id"],
        )
        if order is None:
            raise CapabilityError("ORDER_NOT_FOUND", "The order is unavailable.")
        if order.payment_status == "paid":
            raise CapabilityError(
                "ORDER_PAID_REFUND_REQUIRED",
                "Paid orders cannot be cancelled until a valid refund has been completed.",
            )
        if order.status in {"cancelled", "completed", "failed"}:
            raise CapabilityError(
                "ORDER_NOT_CANCELLABLE",
                "The order is not in a cancellable state.",
            )

    def handler(payload, context):
        validate_request(payload, context)
        result = update(
            business_id=int(context.tenant.business_id),
            order_id=payload["order_id"],
            actor_id=int(context.actor.actor_id),
            status="cancelled",
        )
        return {"id": result.order_id, "status": result.status}

    return CapabilityDefinition(
        capability_id="orders.cancel",
        version="1.0.0",
        summary="Cancel an unpaid restaurant order",
        description=(
            "Cancel an unpaid order in the verified restaurant and release only "
            "its remaining inventory reservation. Actual consumption is never "
            "reversed. Paid orders require a completed refund first."
        ),
        input_schema=INPUT_SCHEMA,
        output_schema=OUTPUT_SCHEMA,
        handler=handler,
        allowed_actor_types=frozenset({ActorType.RESTAURANT_MEMBER}),
        tenant_mode=TenantMode.REQUIRED,
        effect=Effect.WRITE,
        risk=Risk.HIGH,
        required_scopes=frozenset({_CANCEL_PERMISSION}),
        confirmation=ConfirmationMode.EXPLICIT_USER,
        idempotency=IdempotencyMode.REQUIRED,
        data_classification="internal",
        allowed_disclosure_purposes=frozenset({"restaurant_order_management"}),
        rate_limit_class="restaurant_order_mutation",
        availability=Availability.CONFIRMATION_ONLY,
        preflight_handler=validate_request,
    )


def build_restaurant_member_order_cancel_registry(
    *, cancel_order=None, get_order=None,
) -> CapabilityRegistry:
    registry = CapabilityRegistry()
    registry.register(
        build_restaurant_member_order_cancel_capability(
            cancel_order=cancel_order,
            get_order=get_order,
        )
    )
    return registry
