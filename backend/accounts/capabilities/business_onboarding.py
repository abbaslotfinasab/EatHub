"""Canonical MCP capability for authenticated business onboarding."""
from __future__ import annotations

from typing import Any, Mapping

from accounts.application.business_onboarding import CreateBusiness
from accounts.currency import validate_iso_4217_currency
from django.core.exceptions import ValidationError as DjangoValidationError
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
DISCLOSURE_PURPOSE = "business_onboarding"
RATE_LIMIT_CLASS = "account_business_onboarding"

_INPUT = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "type": "object",
    "additionalProperties": False,
    "required": ["name", "default_currency"],
    "properties": {
        "name": {"type": "string", "minLength": 1, "maxLength": 255},
        "default_currency": {"type": "string", "pattern": "^[A-Z]{3}$"},
        "number": {"type": "string", "maxLength": 20, "default": ""},
        "address": {"type": "string", "maxLength": 1000, "default": ""},
    },
}
_OUTPUT = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "type": "object",
    "additionalProperties": False,
    "required": ["created", "business_id", "business_name"],
    "properties": {
        "created": {"type": "boolean", "const": True},
        "business_id": {"type": "integer", "minimum": 1},
        "business_name": {"type": "string"},
    },
}


def build_business_onboarding_capability_registry(
    *, use_case: CreateBusiness | None = None
) -> CapabilityRegistry:
    """Build a single-account onboarding capability; tenant is not client-selected."""
    service = use_case

    def create_business(payload: Mapping[str, Any], context) -> Mapping[str, Any]:
        actor_id = context.actor.actor_id
        if not isinstance(actor_id, str) or not actor_id.isdecimal() or int(actor_id) < 1:
            raise CapabilityError(
                "AUTHENTICATION_REQUIRED",
                "The authenticated EatHub account is unavailable.",
            )

        name = payload["name"].strip()
        if not name:
            raise CapabilityError("VALIDATION_ERROR", "Business name cannot be empty.")
        number = payload.get("number", "").strip()
        address = payload.get("address", "").strip()
        default_currency = payload["default_currency"]
        try:
            validate_iso_4217_currency(default_currency)
        except DjangoValidationError as exc:
            raise CapabilityError("VALIDATION_ERROR", "A valid ISO 4217 currency code is required.") from exc

        nonlocal service
        if service is None:
            from accounts.composition import create_business

            service = create_business()

        result = service.execute(
            user_id=int(actor_id),
            name=name,
            number=number,
            address=address,
            logo=None,
            default_currency=default_currency,
        )
        return {
            "created": True,
            "business_id": result.business_id,
            "business_name": result.business_name,
        }

    registry = CapabilityRegistry()
    registry.register(CapabilityDefinition(
        capability_id="businesses.create",
        version=VERSION,
        summary="Create a business for my EatHub account",
        description=(
            "Create a business and its initial Owner membership for the authenticated "
            "EatHub account. The account identity is resolved from the verified token; "
            "the caller cannot choose a user or tenant."
        ),
        input_schema=_INPUT,
        output_schema=_OUTPUT,
        handler=create_business,
        allowed_actor_types=frozenset({ActorType.RESTAURANT_MEMBER}),
        tenant_mode=TenantMode.PUBLIC,
        effect=Effect.WRITE,
        risk=Risk.MEDIUM,
        # OAuth scopes are enforced by the MCP adapter OAuthScopePolicy. This
        # tenantless account context intentionally has no restaurant RBAC grants.
        required_scopes=frozenset(),
        idempotency=IdempotencyMode.REQUIRED,
        data_classification="private",
        allowed_disclosure_purposes=frozenset({DISCLOSURE_PURPOSE}),
        rate_limit_class=RATE_LIMIT_CLASS,
        availability=Availability.IMPLEMENTED,
    ))
    return registry
