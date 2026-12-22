"""High-risk, explicitly confirmed owner-only employee deactivation."""
from __future__ import annotations

from typing import Any, Mapping

from accounts.application.deactivate_employee import (
    EmployeeDeactivationConflict,
    EmployeeDeactivationDenied,
    EmployeeDeactivationUnavailable,
)
from capabilities.registry import CapabilityDefinition, CapabilityRegistry
from capabilities.types import (
    ActorType, Availability, CapabilityError, ConfirmationMode, Effect,
    IdempotencyMode, Risk, TenantMode,
)

VERSION = "1.0.0"
DISCLOSURE_PURPOSE = "business_staff_management"
RATE_LIMIT_CLASS = "business_employee_membership_mutation"
RBAC_PERMISSION = "employees.manage"

INPUT_SCHEMA = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "type": "object",
    "additionalProperties": False,
    "required": ["membership_id"],
    "properties": {"membership_id": {"type": "integer", "minimum": 1}},
}
OUTPUT_SCHEMA = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "type": "object",
    "additionalProperties": False,
    "required": ["membership_id", "deactivated"],
    "properties": {
        "membership_id": {"type": "integer", "minimum": 1},
        "deactivated": {"type": "boolean", "const": True},
    },
}


def build_employee_deactivation_capability_registry(*, use_case=None) -> CapabilityRegistry:
    service = use_case

    def deactivate(payload: Mapping[str, Any], context) -> Mapping[str, Any]:
        actor_id = context.actor.actor_id
        business_id = context.tenant.business_id
        if (
            not isinstance(actor_id, str) or not actor_id.isdecimal() or int(actor_id) < 1
            or not isinstance(business_id, str) or not business_id.isdecimal() or int(business_id) < 1
        ):
            raise CapabilityError("TENANT_CONTEXT_INVALID", "A verified restaurant membership is required.")
        if RBAC_PERMISSION not in context.actor.permissions:
            raise CapabilityError("PERMISSION_DENIED", "Only an authorized business owner can deactivate employees.")
        if (
            context.confirmation is None
            or context.confirmation.expected_membership_active is not True
            or type(context.confirmation.expected_current_role_id) is not int
            or context.confirmation.expected_current_role_id < 1
        ):
            raise CapabilityError(
                "CONFIRMATION_BINDING_MISMATCH",
                "A valid confirmation of the employee's active membership is required.",
            )

        nonlocal service
        if service is None:
            from accounts.composition import deactivate_employee
            service = deactivate_employee()
        try:
            membership_id = service.execute(
                actor_id=int(actor_id),
                business_id=int(business_id),
                membership_id=payload["membership_id"],
                expected_active=context.confirmation.expected_membership_active,
                expected_current_role_id=context.confirmation.expected_current_role_id,
            )
        except EmployeeDeactivationDenied as exc:
            raise CapabilityError("PERMISSION_DENIED", "Only an authorized owner may deactivate another employee.") from exc
        except EmployeeDeactivationUnavailable as exc:
            raise CapabilityError("EMPLOYEE_MEMBERSHIP_UNAVAILABLE", "The selected employee is unavailable.") from exc
        except EmployeeDeactivationConflict as exc:
            raise CapabilityError("EMPLOYEE_DEACTIVATION_CONFLICT", str(exc)) from exc
        return {"membership_id": membership_id, "deactivated": True}

    registry = CapabilityRegistry()
    registry.register(CapabilityDefinition(
        capability_id="employees.deactivate",
        version=VERSION,
        summary="Deactivate an employee's membership in the selected business",
        description=(
            "Deactivate an active employee membership in the verified business. Only an active "
            "Owner with employees.manage may do this. Owners cannot deactivate themselves, and "
            "the last active Owner cannot be deactivated. The membership is retained and may be "
            "reactivated only through the account invitation lifecycle. Explicit confirmation is required."
        ),
        input_schema=INPUT_SCHEMA,
        output_schema=OUTPUT_SCHEMA,
        handler=deactivate,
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
