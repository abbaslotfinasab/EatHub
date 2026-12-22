"""Confirmed owner-only capability for changing one restaurant's currency."""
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
    "required": ["currency_code"],
    "additionalProperties": False,
    "properties": {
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


def build_business_currency_update_capability_registry(*, use_case=None) -> CapabilityRegistry:
    """Build the confirmation-only owner currency configuration capability."""
    service = use_case

    def update_currency(payload: Mapping[str, Any], context) -> Mapping[str, Any]:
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
        if RBAC_PERMISSION not in context.actor.permissions:
            raise CapabilityError(
                "PERMISSION_DENIED",
                "Only an authorized business owner can change the restaurant currency.",
            )

        nonlocal service
        if service is None:
            from accounts.composition import update_business_profile

            service = update_business_profile()
        try:
            service.execute(
                business_id=int(business_id),
                currency_code=payload["currency_code"],
            )
        except BusinessProfileNotFoundError as exc:
            raise CapabilityError(
                "BUSINESS_NOT_FOUND",
                "The selected business is unavailable.",
            ) from exc
        except ValueError as exc:
            raise CapabilityError(
                "CURRENCY_UNSUPPORTED",
                "Choose a currency supported by EatHub.",
            ) from exc
        return {"business_id": int(business_id), "updated": True}

    registry = CapabilityRegistry()
    registry.register(CapabilityDefinition(
        capability_id="businesses.update_currency",
        version=VERSION,
        summary="Set the currency used by the selected restaurant",
        description=(
            "Propose a supported ISO 4217 currency for the selected restaurant. "
            "EatHub requires explicit confirmation before applying the change. "
            "The restaurant is resolved only from the authenticated tenant context."
        ),
        input_schema=INPUT_SCHEMA,
        output_schema=OUTPUT_SCHEMA,
        handler=update_currency,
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
