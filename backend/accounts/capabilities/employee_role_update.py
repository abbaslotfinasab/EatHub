"""High-risk, explicitly confirmed owner-only employee role mutation."""
from __future__ import annotations

from typing import Any, Mapping

from accounts.application.update_employee_role import (
    EmployeeRoleChangeConflict,
    EmployeeRoleChangeDenied,
    EmployeeRoleChangeUnavailable,
)
from capabilities.registry import CapabilityDefinition, CapabilityRegistry
from capabilities.types import (
    ActorType, Availability, CapabilityError, ConfirmationMode, Effect,
    IdempotencyMode, Risk, TenantMode,
)

VERSION = "1.0.0"
DISCLOSURE_PURPOSE = "business_staff_management"
RATE_LIMIT_CLASS = "business_employee_role_mutation"
RBAC_PERMISSION = "employees.manage"

INPUT_SCHEMA = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "type": "object",
    "additionalProperties": False,
    "required": ["membership_id", "role_id"],
    "properties": {
        "membership_id": {"type": "integer", "minimum": 1},
        "role_id": {"type": "integer", "minimum": 1},
    },
}
OUTPUT_SCHEMA = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "type": "object",
    "additionalProperties": False,
    "required": ["membership_id", "updated"],
    "properties": {
        "membership_id": {"type": "integer", "minimum": 1},
        "updated": {"type": "boolean", "const": True},
    },
}


def build_employee_role_update_capability_registry(*, use_case=None) -> CapabilityRegistry:
    service = use_case

    def update_role(payload: Mapping[str, Any], context) -> Mapping[str, Any]:
        actor_id = context.actor.actor_id
        business_id = context.tenant.business_id
        if (
            not isinstance(actor_id, str) or not actor_id.isdecimal() or int(actor_id) < 1
            or not isinstance(business_id, str) or not business_id.isdecimal() or int(business_id) < 1
        ):
            raise CapabilityError("TENANT_CONTEXT_INVALID", "A verified restaurant membership is required.")
        if RBAC_PERMISSION not in context.actor.permissions:
            raise CapabilityError("PERMISSION_DENIED", "Only an authorized business owner can change employee roles.")
        if (
            context.confirmation is None
            or type(context.confirmation.expected_current_role_id) is not int
            or context.confirmation.expected_current_role_id < 1
        ):
            raise CapabilityError(
                "CONFIRMATION_BINDING_MISMATCH",
                "A valid confirmation of the employee's current role is required.",
            )

        nonlocal service
        if service is None:
            from accounts.composition import update_employee_role
            service = update_employee_role()
        try:
            membership_id = service.execute(
                actor_id=int(actor_id),
                business_id=int(business_id),
                membership_id=payload["membership_id"],
                role_id=payload["role_id"],
                expected_current_role_id=context.confirmation.expected_current_role_id,
            )
        except EmployeeRoleChangeDenied as exc:
            raise CapabilityError("PERMISSION_DENIED", "Only an authorized business owner can change employee roles.") from exc
        except EmployeeRoleChangeUnavailable as exc:
            raise CapabilityError("EMPLOYEE_ROLE_TARGET_UNAVAILABLE", "The selected employee or role is unavailable.") from exc
        except EmployeeRoleChangeConflict as exc:
            raise CapabilityError("EMPLOYEE_ROLE_CHANGE_CONFLICT", str(exc)) from exc
        return {"membership_id": membership_id, "updated": True}

    registry = CapabilityRegistry()
    registry.register(CapabilityDefinition(
        capability_id="employees.update_role",
        version=VERSION,
        summary="Change an employee's role in the selected business",
        description=(
            "Change the role of an active employee in the verified business. Only an active "
            "Owner with employees.manage may do this. Owner assignment is not available here, "
            "and the last active Owner cannot be demoted. Explicit user confirmation is required."
        ),
        input_schema=INPUT_SCHEMA,
        output_schema=OUTPUT_SCHEMA,
        handler=update_role,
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
