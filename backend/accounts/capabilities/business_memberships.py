"""Account-scoped discovery of businesses the authenticated EatHub account belongs to."""
from __future__ import annotations

from typing import Any, Mapping

from capabilities.registry import CapabilityDefinition, CapabilityRegistry
from capabilities.types import (
    ActorType,
    Availability,
    CapabilityError,
    Effect,
    IdempotencyMode,
    Risk,
    TenantMode,
)

VERSION = "1.0.0"
DISCLOSURE_PURPOSE = "account_business_discovery"
RATE_LIMIT_CLASS = "account_business_discovery"
MAX_BUSINESSES = 100

INPUT_SCHEMA = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "type": "object",
    "additionalProperties": False,
    "properties": {
        "page": {"type": "integer", "minimum": 1, "maximum": 100000},
        "page_size": {"type": "integer", "minimum": 1, "maximum": MAX_BUSINESSES},
    },
}
OUTPUT_SCHEMA = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "type": "object",
    "required": ["businesses", "page", "page_size", "has_more"],
    "additionalProperties": False,
    "properties": {
        "page": {"type": "integer", "minimum": 1, "maximum": 100000},
        "page_size": {"type": "integer", "minimum": 1, "maximum": MAX_BUSINESSES},
        "businesses": {
            "type": "array",
            "maxItems": MAX_BUSINESSES,
            "items": {
                "type": "object",
                "required": ["business_id", "business_name", "role"],
                "additionalProperties": False,
                "properties": {
                    "business_id": {"type": "integer", "minimum": 1},
                    "business_name": {"type": "string"},
                    "role": {"type": "string"},
                },
            },
        },
        "has_more": {"type": "boolean"},
    },
}


def build_business_memberships_capability_registry(*, resolver=None) -> CapabilityRegistry:
    """Build a bounded account-only query over active server-side memberships."""
    service = resolver

    def list_mine(payload: Mapping[str, Any], context) -> Mapping[str, Any]:
        actor_id = context.actor.actor_id
        if not isinstance(actor_id, str) or not actor_id.isdecimal() or int(actor_id) < 1:
            raise CapabilityError(
                "AUTHENTICATION_REQUIRED",
                "The authenticated EatHub account is unavailable.",
            )

        nonlocal service
        if service is None:
            from accounts.composition import tenant_context_resolver

            service = tenant_context_resolver()

        page = payload.get("page", 1)
        page_size = payload.get("page_size", 50)
        if (
            type(page) is not int or not 1 <= page <= 100000
            or type(page_size) is not int or not 1 <= page_size <= MAX_BUSINESSES
        ):
            raise CapabilityError("VALIDATION_ERROR", "The requested business page is invalid.")

        # Fetch one extra row to determine has_more without unbounded output.
        rows = service.list_active_memberships(
            user_id=int(actor_id),
            limit=page_size + 1,
            offset=(page - 1) * page_size,
        )
        visible = rows[:page_size]
        return {
            "page": page,
            "page_size": page_size,
            "businesses": [
                {
                    "business_id": row.business_id,
                    "business_name": row.business.name,
                    "role": row.role_code,
                }
                for row in visible
            ],
            "has_more": len(rows) > page_size,
        }

    registry = CapabilityRegistry()
    registry.register(CapabilityDefinition(
        capability_id="businesses.list_mine",
        version=VERSION,
        summary="List my EatHub businesses",
        description=(
            "List active businesses where the authenticated EatHub account has "
            "an active membership. The account identity comes from the verified "
            "MCP principal. This account-scoped query does not select or grant "
            "access to a business; each later tenant operation must resolve "
            "the selected business against the live membership graph."
        ),
        input_schema=INPUT_SCHEMA,
        output_schema=OUTPUT_SCHEMA,
        handler=list_mine,
        allowed_actor_types=frozenset({ActorType.RESTAURANT_MEMBER}),
        tenant_mode=TenantMode.PUBLIC,
        effect=Effect.READ,
        risk=Risk.LOW,
        required_scopes=frozenset(),
        idempotency=IdempotencyMode.NOT_APPLICABLE,
        data_classification="private",
        allowed_disclosure_purposes=frozenset({DISCLOSURE_PURPOSE}),
        rate_limit_class=RATE_LIMIT_CLASS,
        availability=Availability.IMPLEMENTED,
    ))
    return registry
