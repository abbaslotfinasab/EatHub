"""Confirmed Owner-only employee role update capability."""
from __future__ import annotations
from typing import Any, Mapping

from accounts.application.employee_role_update import EmployeeRoleUpdateDenied, EmployeeRoleUpdateUnavailable
from capabilities.registry import CapabilityDefinition, CapabilityRegistry
from capabilities.types import ActorType, Availability, CapabilityError, ConfirmationMode, Effect, IdempotencyMode, Risk, TenantMode

VERSION = "1.0.0"
DISCLOSURE_PURPOSE = "business_staff_management"
RATE_LIMIT_CLASS = "employee_role_mutation"
RBAC_PERMISSION = "employees.update"
INPUT_SCHEMA = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "type": "object", "additionalProperties": False,
    "required": ["membership_id", "role_id"],
    "properties": {
        "membership_id": {"type": "integer", "minimum": 1},
        "role_id": {"type": "integer", "minimum": 1},
    },
}
OUTPUT_SCHEMA = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "type": "object", "additionalProperties": False,
    "required": ["membership_id", "updated"],
    "properties": {"membership_id": {"type": "integer", "minimum": 1}, "updated": {"type": "boolean", "const": True}},
}


def build_employee_role_update_capability_registry(*, service=None) -> CapabilityRegistry:
    application_service = service

    def validate(payload: Mapping[str, Any], context) -> tuple[int, int, int]:
        actor_id, business_id = context.actor.actor_id, context.tenant.business_id
        membership_id, role_id = payload.get("membership_id"), payload.get("role_id")
        if not isinstance(actor_id, str) or not actor_id.isascii() or not actor_id.isdecimal() or int(actor_id) < 1 or not isinstance(business_id, str) or not business_id.isascii() or not business_id.isdecimal() or int(business_id) < 1:
            raise CapabilityError("TENANT_CONTEXT_INVALID", "A verified restaurant Owner context is required.")
        if RBAC_PERMISSION not in context.actor.permissions:
            raise CapabilityError("PERMISSION_DENIED", "Only an authorized Owner can change employee roles.")
        if type(membership_id) is not int or membership_id < 1 or type(role_id) is not int or role_id < 1:
            raise CapabilityError("VALIDATION_ERROR", "A valid employee membership and role are required.")
        return int(actor_id), int(business_id), membership_id

    def update_role(payload: Mapping[str, Any], context) -> Mapping[str, Any]:
        actor_id, business_id, membership_id = validate(payload, context)
        nonlocal application_service
        if application_service is None:
            from accounts.composition import update_employee_role
            application_service = update_employee_role()
        try:
            application_service.execute(actor_id=actor_id, business_id=business_id, membership_id=membership_id, role_id=payload["role_id"])
        except EmployeeRoleUpdateDenied as exc:
            raise CapabilityError("PERMISSION_DENIED", "Only an active Owner can change non-owner employee roles.") from exc
        except EmployeeRoleUpdateUnavailable as exc:
            raise CapabilityError("EMPLOYEE_OR_ROLE_UNAVAILABLE", "The selected employee or role is unavailable.") from exc
        return {"membership_id": membership_id, "updated": True}

    registry = CapabilityRegistry()
    registry.register(CapabilityDefinition(
        capability_id="employees.update_role", version=VERSION,
        summary="Change a non-owner employee's role",
        description=("Propose a role change for an active employee in the selected business. "
                     "Only a system Owner with the live employees.update permission may execute it. "
                     "Owner memberships and Owner role assignments are prohibited. Explicit confirmation is required."),
        input_schema=INPUT_SCHEMA, output_schema=OUTPUT_SCHEMA, handler=update_role,
        allowed_actor_types=frozenset({ActorType.RESTAURANT_MEMBER}), tenant_mode=TenantMode.REQUIRED,
        effect=Effect.WRITE, risk=Risk.HIGH, required_scopes=frozenset({RBAC_PERMISSION}),
        confirmation=ConfirmationMode.EXPLICIT_USER, idempotency=IdempotencyMode.REQUIRED,
        data_classification="private", allowed_disclosure_purposes=frozenset({DISCLOSURE_PURPOSE}),
        rate_limit_class=RATE_LIMIT_CLASS, availability=Availability.CONFIRMATION_ONLY,
        preflight_handler=lambda payload, context: validate(payload, context),
    ))
    return registry
