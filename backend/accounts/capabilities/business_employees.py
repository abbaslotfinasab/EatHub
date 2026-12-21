"""Tenant-scoped, permission-gated business employee discovery capability."""
from __future__ import annotations

from typing import Any, Mapping

from accounts.application.list_business_employees import (
    BusinessEmployeesAccessDenied,
    MAX_PAGE_SIZE,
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
DISCLOSURE_PURPOSE = "business_staff_management"
RATE_LIMIT_CLASS = "business_employees_read"

INPUT_SCHEMA = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "type": "object",
    "additionalProperties": False,
    "properties": {
        "page": {"type": "integer", "minimum": 1, "maximum": 100000},
        "page_size": {"type": "integer", "minimum": 1, "maximum": MAX_PAGE_SIZE},
    },
}
OUTPUT_SCHEMA = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "type": "object",
    "additionalProperties": False,
    "required": ["employees", "page", "page_size", "has_more"],
    "properties": {
        "page": {"type": "integer", "minimum": 1, "maximum": 100000},
        "page_size": {"type": "integer", "minimum": 1, "maximum": MAX_PAGE_SIZE},
        "has_more": {"type": "boolean"},
        "employees": {
            "type": "array",
            "maxItems": MAX_PAGE_SIZE,
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["membership_id", "name", "role_name", "role_code"],
                "properties": {
                    "membership_id": {"type": "integer", "minimum": 1},
                    "name": {"type": "string", "maxLength": 200},
                    "role_name": {"type": "string", "maxLength": 100},
                    "role_code": {"type": "string", "maxLength": 50},
                },
            },
        },
    },
}


def build_business_employees_capability_registry(*, service=None) -> CapabilityRegistry:
    application_service = service

    def list_employees(payload: Mapping[str, Any], context) -> Mapping[str, Any]:
        actor_id = context.actor.actor_id
        business_id = context.tenant.business_id
        if not isinstance(actor_id, str) or not actor_id.isdecimal() or int(actor_id) < 1:
            raise CapabilityError("AUTHENTICATION_REQUIRED", "The authenticated EatHub account is unavailable.")
        if not isinstance(business_id, str) or not business_id.isdecimal() or int(business_id) < 1:
            raise CapabilityError("TENANT_CONTEXT_INVALID", "A verified business context is required.")

        page = payload.get("page", 1)
        page_size = payload.get("page_size", 50)
        if type(page) is not int or not 1 <= page <= 100000 or type(page_size) is not int or not 1 <= page_size <= MAX_PAGE_SIZE:
            raise CapabilityError("VALIDATION_ERROR", "The requested employee page is invalid.")

        nonlocal application_service
        if application_service is None:
            from accounts.composition import list_business_employees
            application_service = list_business_employees()
        try:
            employees, has_more = application_service.execute(
                actor_id=int(actor_id),
                business_id=int(business_id),
                page=page,
                page_size=page_size,
            )
        except BusinessEmployeesAccessDenied as exc:
            raise CapabilityError(
                "PERMISSION_DENIED",
                "The authenticated member cannot view employees for this business.",
            ) from exc

        return {
            "page": page,
            "page_size": page_size,
            "has_more": has_more,
            "employees": [
                {
                    "membership_id": employee.membership_id,
                    "name": employee.display_name,
                    "role_name": employee.role_name,
                    "role_code": employee.role_code,
                }
                for employee in employees
            ],
        }

    registry = CapabilityRegistry()
    registry.register(CapabilityDefinition(
        capability_id="employees.list",
        version=VERSION,
        summary="List active members of the selected business",
        description=(
            "List active business members and their assigned roles. Business context "
            "comes only from the authenticated server-resolved tenant. The canonical "
            "Accounts use case requires the live employees.view permission. Personal "
            "email addresses and phone numbers are not returned."
        ),
        input_schema=INPUT_SCHEMA,
        output_schema=OUTPUT_SCHEMA,
        handler=list_employees,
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
