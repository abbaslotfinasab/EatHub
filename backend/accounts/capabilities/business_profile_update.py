"""Confirmed owner-only MCP capability for updating business profile text fields."""
from __future__ import annotations

from typing import Any, Mapping

from accounts.application.update_business_profile import BusinessProfileNotFoundError
from accounts.currencies import CURRENCY_MINOR_UNITS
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

VERSION = "1.0.0"
DISCLOSURE_PURPOSE = "business_profile_management"
RATE_LIMIT_CLASS = "business_profile_mutation"
RBAC_PERMISSION = "business.profile.update"

INPUT_SCHEMA = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "type": "object",
    "minProperties": 1,
    "additionalProperties": False,
    "properties": {
        "name": {"type": "string", "minLength": 1, "maxLength": 255, "pattern": ".*\\S.*"},
        "number": {"type": "string", "maxLength": 20},
        "address": {"type": "string", "maxLength": 2000},
        "currency_code": {"type": "string", "enum": sorted(CURRENCY_MINOR_UNITS)},
    },
}
OUTPUT_SCHEMA = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "type": "object",
    "required": ["business_id", "updated"],
    "additionalProperties": False,
    "properties": {
        "business_id": {"type": "integer", "minimum": 1},
        "updated": {"type": "boolean", "const": True},
    },
}


def build_business_profile_update_capability_registry(*, use_case=None) -> CapabilityRegistry:
    """Build the confirmation-only profile update capability."""
    service = use_case

    def update_profile(payload: Mapping[str, Any], context) -> Mapping[str, Any]:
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
        # The permission is loaded from the live EatHub Membership/RBAC graph.
        # It is not inferred from a client-supplied role or OAuth scope.
        if RBAC_PERMISSION not in context.actor.permissions:
            raise CapabilityError(
                "PERMISSION_DENIED",
                "Only an authorized business owner can update this profile.",
            )

        nonlocal service
        if service is None:
            from accounts.composition import update_business_profile

            service = update_business_profile()
        try:
            service.execute(business_id=int(business_id), **dict(payload))
        except BusinessProfileNotFoundError as exc:
            raise CapabilityError(
                "BUSINESS_NOT_FOUND",
                "The selected business is unavailable.",
            ) from exc
        return {"business_id": int(business_id), "updated": True}

    registry = CapabilityRegistry()
    registry.register(CapabilityDefinition(
        capability_id="businesses.update_profile",
        version=VERSION,
        summary="Update the selected business profile",
        description=(
            "Propose a text-only update to the selected business name, phone "
            "number, address or ISO 4217 currency. EatHub requires explicit confirmation before "
            "the change is applied. Business identity is taken only from the "
            "authenticated tenant context; logo and file operations are not supported."
        ),
        input_schema=INPUT_SCHEMA,
        output_schema=OUTPUT_SCHEMA,
        handler=update_profile,
        allowed_actor_types=frozenset({ActorType.RESTAURANT_MEMBER}),
        tenant_mode=TenantMode.REQUIRED,
        effect=Effect.WRITE,
        risk=Risk.HIGH,
        required_scopes=frozenset({RBAC_PERMISSION}),
        confirmation=ConfirmationMode.EXPLICIT_USER,
        idempotency=IdempotencyMode.REQUIRED,
        data_classification="private",
        allowed_disclosure_purposes=frozenset({DISCLOSURE_PURPOSE}),
        rate_limit_class=RATE_LIMIT_CLASS,
        availability=Availability.CONFIRMATION_ONLY,
    ))
    return registry
