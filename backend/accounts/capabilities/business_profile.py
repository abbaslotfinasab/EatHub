"""Authenticated tenant-scoped MCP capability for reading a business profile."""
from __future__ import annotations

from typing import Any, Mapping

from accounts.application.get_business_profile import (
    BusinessProfileNotFoundError,
    GetBusinessProfile,
)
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
DISCLOSURE_PURPOSE = "business_profile_management"
RATE_LIMIT_CLASS = "business_profile_read"

_INPUT = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "type": "object",
    "additionalProperties": False,
    "properties": {},
}
_OUTPUT = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "type": "object",
    "additionalProperties": False,
    "required": ["business_id", "name", "slug", "logo_url", "number", "address"],
    "properties": {
        "business_id": {"type": "integer", "minimum": 1},
        "name": {"type": "string"},
        "slug": {"type": "string"},
        "logo_url": {"type": ["string", "null"]},
        "number": {"type": ["string", "null"]},
        "address": {"type": "string"},
    },
}


def build_business_profile_capability_registry(
    *, use_case: GetBusinessProfile | None = None
) -> CapabilityRegistry:
    """Build the profile read tool; tenant identity comes only from trusted context."""
    service = use_case

    def get_profile(_payload: Mapping[str, Any], context) -> Mapping[str, Any]:
        value = context.tenant.business_id
        if not isinstance(value, str) or not value.isdecimal() or int(value) < 1:
            raise CapabilityError(
                "TENANT_CONTEXT_INVALID",
                "A verified business context is required.",
            )

        nonlocal service
        if service is None:
            from accounts.composition import get_business_profile

            service = get_business_profile()

        try:
            profile = service.execute(business_id=int(value))
        except BusinessProfileNotFoundError as exc:
            raise CapabilityError(
                "BUSINESS_NOT_FOUND",
                "The selected business is unavailable.",
            ) from exc

        return {
            "business_id": profile.id,
            "name": profile.name,
            "slug": profile.slug,
            "logo_url": profile.logo_url,
            "number": profile.number,
            "address": profile.address,
        }

    registry = CapabilityRegistry()
    registry.register(CapabilityDefinition(
        capability_id="businesses.get_profile",
        version=VERSION,
        summary="Get the selected business profile",
        description=(
            "Read the profile for the business selected in the authenticated "
            "EatHub session. Business identity is taken from trusted tenant "
            "context; callers cannot select another business in tool input."
        ),
        input_schema=_INPUT,
        output_schema=_OUTPUT,
        handler=get_profile,
        allowed_actor_types=frozenset({ActorType.RESTAURANT_MEMBER}),
        tenant_mode=TenantMode.REQUIRED,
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
