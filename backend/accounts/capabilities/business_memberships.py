"""Account-scoped discovery of active business memberships."""
from __future__ import annotations

from typing import Any, Mapping

from capabilities.registry import CapabilityDefinition, CapabilityRegistry
from capabilities.types import (
    ActorType, Availability, CapabilityError, Effect, IdempotencyMode,
    Risk, TenantMode,
)

VERSION = "1.0.0"
DISCLOSURE_PURPOSE = "account_business_discovery"
RATE_LIMIT_CLASS = "account_business_discovery"
MAX_PAGE_SIZE = 100
MAX_PAGE = 100000

INPUT_SCHEMA = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "type": "object",
    "additionalProperties": False,
    "properties": {
        "page": {"type": "integer", "minimum": 1, "maximum": MAX_PAGE},
        "page_size": {"type": "integer", "minimum": 1, "maximum": MAX_PAGE_SIZE},
    },
}
OUTPUT_SCHEMA = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "type": "object",
    "required": ["businesses", "page", "page_size", "has_more"],
    "additionalProperties": False,
    "properties": {
        "page": {"type": "integer", "minimum": 1, "maximum": MAX_PAGE},
        "page_size": {"type": "integer", "minimum": 1, "maximum": MAX_PAGE_SIZE},
        "businesses": {
            "type": "array", "maxItems": MAX_PAGE_SIZE,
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
    """Compose a bounded account-only query using the verified MCP actor."""
    service = resolver

    def list_mine(payload: Mapping[str, Any], context) -> Mapping[str, Any]:
        actor_id = context.actor.actor_id
        if not isinstance(actor_id, str) or not actor_id.isascii() or not actor_id.isdecimal() or int(actor_id) < 1:
            raise CapabilityError("AUTHENTICATION_REQUIRED", "The authenticated account is unavailable.")
        page = payload.get("page", 1)
        page_size = payload.get("page_size", 50)
        if type(page) is not int or not 1 <= page <= MAX_PAGE or type(page_size) is not int or not 1 <= page_size <= MAX_PAGE_SIZE:
            raise CapabilityError("VALIDATION_ERROR", "The requested business page is invalid.")

        nonlocal service
        if service is None:
            from accounts.composition import tenant_context_resolver
            service = tenant_context_resolver()

        rows = service.list_active_memberships(
            user_id=int(actor_id),
            limit=page_size + 1,
            offset=(page - 1) * page_size,
        )
        visible = rows[:page_size]
        return {
            "businesses": [
                {"business_id": row.business_id, "business_name": row.business.name, "role": row.role_code}
                for row in visible
            ],
            "page": page,
            "page_size": page_size,
            "has_more": len(rows) > page_size,
        }

    registry = CapabilityRegistry()
    registry.register(CapabilityDefinition(
        capability_id="businesses.list_mine",
        version=VERSION,
        summary="List my EatHub businesses",
        description=(
            "List active businesses where the verified EatHub account has an active membership. "
            "This account-scoped query does not select or grant access to a business; every later "
            "tenant-scoped operation must independently resolve the live membership."
        ),
        input_schema=INPUT_SCHEMA,
        output_schema=OUTPUT_SCHEMA,
        handler=list_mine,
        allowed_actor_types=frozenset({ActorType.RESTAURANT_MEMBER}),
        tenant_mode=TenantMode.PUBLIC,
        effect=Effect.READ,
        risk=Risk.LOW,
        idempotency=IdempotencyMode.NOT_APPLICABLE,
        data_classification="private",
        allowed_disclosure_purposes=frozenset({DISCLOSURE_PURPOSE}),
        rate_limit_class=RATE_LIMIT_CLASS,
        availability=Availability.IMPLEMENTED,
    ))
    return registry
