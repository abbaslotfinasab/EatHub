"""Owner-only, tenant-scoped discovery of roles assignable to new business members."""
from __future__ import annotations

from typing import Any, Mapping

from accounts.application.list_invitable_roles import InvitableRolesAccessDenied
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
DISCLOSURE_PURPOSE = "business_staff_management"
RATE_LIMIT_CLASS = "business_invite_roles_read"

INPUT_SCHEMA = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "type": "object",
    "additionalProperties": False,
    "properties": {},
}
OUTPUT_SCHEMA = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "type": "object",
    "additionalProperties": False,
    "required": ["roles"],
    "properties": {
        "roles": {
            "type": "array",
            "maxItems": 100,
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["role_id", "name", "code"],
                "properties": {
                    "role_id": {"type": "integer", "minimum": 1},
                    "name": {"type": "string", "minLength": 1, "maxLength": 100},
                    "code": {"type": "string", "minLength": 1, "maxLength": 50},
                },
            },
        },
    },
}


def build_invitable_roles_capability_registry(*, service=None) -> CapabilityRegistry:
    """Build the capability over the canonical Accounts application use case."""
    application_service = service

    def list_roles(_payload: Mapping[str, Any], context) -> Mapping[str, Any]:
        actor_id = context.actor.actor_id
        business_id = context.tenant.business_id
        if not isinstance(actor_id, str) or not actor_id.isdecimal() or int(actor_id) < 1:
            raise CapabilityError(
                "AUTHENTICATION_REQUIRED",
                "The authenticated EatHub account is unavailable.",
            )
        if not isinstance(business_id, str) or not business_id.isdecimal() or int(business_id) < 1:
            raise CapabilityError(
                "TENANT_CONTEXT_INVALID",
                "A verified business context is required.",
            )

        nonlocal application_service
        if application_service is None:
            from accounts.composition import list_invitable_roles

            application_service = list_invitable_roles()
        try:
            roles = application_service.execute(
                actor_id=int(actor_id),
                business_id=int(business_id),
            )
        except InvitableRolesAccessDenied as exc:
            raise CapabilityError(
                "PERMISSION_DENIED",
                "Only an authorized business Owner can view assignable staff roles.",
            ) from exc
        return {
            "roles": [
                {"role_id": role.role_id, "name": role.name, "code": role.code}
                for role in roles
            ]
        }

    registry = CapabilityRegistry()
    registry.register(CapabilityDefinition(
        capability_id="businesses.list_invitable_roles",
        version=VERSION,
        summary="List roles available for staff invitations",
        description=(
            "List roles that may be assigned to new members in the selected business. "
            "The selected business comes only from verified tenant context. The canonical "
            "Accounts use case requires an active Owner membership and employees.create "
            "permission. The Owner role is never returned or assignable through invitations."
        ),
        input_schema=INPUT_SCHEMA,
        output_schema=OUTPUT_SCHEMA,
        handler=list_roles,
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
