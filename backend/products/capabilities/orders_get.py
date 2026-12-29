"""Tenant-scoped, privacy-minimized restaurant-member order detail capability."""
from __future__ import annotations

from capabilities.registry import CapabilityDefinition, CapabilityRegistry
from capabilities.types import ActorType, Availability, Effect, Risk, TenantMode
from products.application.get_order_detail import GetOrderDetail
from products.infrastructure.django.order_application_read_repository import (
    DjangoOrderApplicationReadRepository,
)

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
    "required": [
        "id", "order_type", "currency", "status", "created_at", "updated_at",
        "items", "items_truncated",
    ],
    "properties": {
        "id": {"type": "integer", "minimum": 1},
        "order_type": {"type": "string"},
        "currency": {"type": ["string", "null"], "pattern": "^[A-Z]{3}$"},
        "status": {"type": "string"},
        "created_at": {"type": "string"},
        "updated_at": {"type": "string"},
        "items": {
            "type": "array",
            "maxItems": 10,
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["name", "quantity"],
                "properties": {
                    "name": {"type": "string", "maxLength": 120},
                    "quantity": {"type": "integer", "minimum": 1},
                },
            },
        },
        "items_truncated": {"type": "boolean"},
    },
}


def build_restaurant_member_order_detail_capability(*, get_order_detail=None):
    """Build orders.get using the canonical tenant-scoped application query."""
    use_case = get_order_detail or GetOrderDetail(
        DjangoOrderApplicationReadRepository()
    )

    def handler(payload, context):
        business_id = context.tenant.business_id
        if (
            not isinstance(business_id, str)
            or not business_id.isdecimal()
            or int(business_id) < 1
        ):
            from capabilities.types import CapabilityError
            raise CapabilityError(
                "TENANT_CONTEXT_INVALID",
                "A verified restaurant context is required.",
            )

        order = use_case.execute(
            business_id=int(business_id),
            order_id=payload["order_id"],
        )
        if order is None:
            from capabilities.types import CapabilityError
            raise CapabilityError(
                "ORDER_NOT_FOUND",
                "The requested order is not available.",
            )

        items = tuple(order.items)
        visible_items = items[:10]
        return {
            "id": order.id,
            "order_type": order.order_type,
            "currency": order.currency,
            "status": order.status,
            "created_at": order.created_at.isoformat(),
            "updated_at": order.updated_at.isoformat(),
            "items": [
                {"name": item.menu_item_name, "quantity": item.quantity}
                for item in visible_items
            ],
            "items_truncated": len(items) > len(visible_items),
        }

    return CapabilityDefinition(
        capability_id="orders.get",
        version="1.0.0",
        summary="Get a restaurant order",
        description=(
            "Retrieve one order belonging to the authenticated restaurant. "
            "Returns status, timestamps and a bounded item summary; excludes "
            "customer identity, notes, prices, payment and inventory details."
        ),
        input_schema=INPUT_SCHEMA,
        output_schema=OUTPUT_SCHEMA,
        handler=handler,
        allowed_actor_types=frozenset({ActorType.RESTAURANT_MEMBER}),
        tenant_mode=TenantMode.REQUIRED,
        effect=Effect.READ,
        risk=Risk.LOW,
        required_scopes=frozenset({"orders.view"}),
        allowed_disclosure_purposes=frozenset({"restaurant_order_management"}),
        rate_limit_class="restaurant_order_read",
        availability=Availability.IMPLEMENTED,
        data_classification="confidential",
    )


def build_restaurant_member_order_detail_registry(*, get_order_detail=None):
    registry = CapabilityRegistry()
    registry.register(
        build_restaurant_member_order_detail_capability(
            get_order_detail=get_order_detail
        )
    )
    return registry
