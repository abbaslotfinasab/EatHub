"""Canonical Tax Policy publication/retirement capabilities.

These definitions are transport-neutral. MCP and other adapters must publish them
explicitly; this module never mounts routes or enables a production endpoint.
"""
from __future__ import annotations

from datetime import datetime
from typing import Any, Mapping

from django.utils import timezone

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
    payload_digest,
)
from tax_policy.application.publication import (
    ExecuteTaxPolicyConfirmation,
    PrepareTaxPolicyConfirmation,
    TaxPolicyConfirmationConflictError,
    TaxPolicyConfirmationError,
)
from tax_policy.composition import (
    execute_tax_policy_confirmation,
    prepare_tax_policy_confirmation,
)

INPUT_PREPARE_SCHEMA = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "type": "object",
    "additionalProperties": False,
    "required": [
        "action",
        "policy_version_id",
        "expected_revision",
        "expected_digest",
        "effective_to",
    ],
    "properties": {
        "action": {"type": "string", "enum": ["publish", "retire"]},
        "policy_version_id": {"type": "integer", "minimum": 1},
        "expected_revision": {"type": "integer", "minimum": 1},
        "expected_digest": {"type": "string", "pattern": "^[0-9a-f]{64}$"},
        "effective_to": {"type": ["string", "null"], "format": "date-time"},
    },
}

OUTPUT_PREPARE_SCHEMA = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "type": "object",
    "additionalProperties": False,
    "required": ["confirmation_id", "action", "policy_version_id", "expires_at", "idempotency_key"],
    "properties": {
        "confirmation_id": {"type": "integer", "minimum": 1},
        "action": {"type": "string", "enum": ["publish", "retire"]},
        "policy_version_id": {"type": "integer", "minimum": 1},
        "expires_at": {"type": "string", "format": "date-time"},
        "idempotency_key": {"type": "string", "minLength": 1, "maxLength": 200},
    },
}

INPUT_EXECUTE_SCHEMA = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "type": "object",
    "additionalProperties": False,
    "required": ["action", "confirmation_id"],
    "properties": {
        "action": {"type": "string", "enum": ["publish", "retire"]},
        "confirmation_id": {"type": "integer", "minimum": 1},
    },
}

OUTPUT_EXECUTE_SCHEMA = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "type": "object",
    "additionalProperties": False,
    "required": [
        "policy_version_id",
        "business_id",
        "action",
        "status",
        "revision",
        "effective_from",
        "effective_to",
        "replayed",
    ],
    "properties": {
        "policy_version_id": {"type": "integer", "minimum": 1},
        "business_id": {"type": "integer", "minimum": 1},
        "action": {"type": "string", "enum": ["publish", "retire"]},
        "status": {"type": "string", "enum": ["published", "retired"]},
        "revision": {"type": "integer", "minimum": 1},
        "effective_from": {"type": "string", "format": "date-time"},
        "effective_to": {"type": ["string", "null"], "format": "date-time"},
        "replayed": {"type": "boolean"},
    },
}

_MEMBER_ACTORS = frozenset({ActorType.RESTAURANT_MEMBER})
_REQUIRED_PERMISSION = frozenset({"tax.policy.publish"})
_DISCLOSURE_PURPOSE = frozenset({"restaurant_tax_policy_management"})


def _trusted_positive_id(value: Any, *, label: str) -> int:
    if not isinstance(value, str) or not value.isdecimal() or int(value) < 1:
        raise CapabilityError(
            "TENANT_CONTEXT_INVALID" if label == "business" else "AUTHENTICATION_REQUIRED",
            f"A trusted {label} context is required.",
        )
    return int(value)


def _parse_aware_datetime(value: str) -> datetime:
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except (TypeError, ValueError):
        raise CapabilityError("VALIDATION_ERROR", "effective_to must be an RFC 3339 timestamp.")
    if parsed.utcoffset() is None:
        raise CapabilityError("VALIDATION_ERROR", "effective_to must include a timezone.")
    return parsed


def build_prepare_tax_policy_confirmation_capability(
    *, use_case: PrepareTaxPolicyConfirmation | None = None,
) -> CapabilityDefinition:
    prepare = use_case or prepare_tax_policy_confirmation()

    def handler(payload: Mapping[str, Any], context) -> Mapping[str, Any]:
        business_id = _trusted_positive_id(context.tenant.business_id, label="business")
        actor_id = _trusted_positive_id(context.actor.actor_id, label="actor")
        effective_to = payload["effective_to"]
        if effective_to is not None:
            effective_to = _parse_aware_datetime(effective_to)
        try:
            result = prepare.execute(
                business_id=business_id,
                policy_version_id=payload["policy_version_id"],
                actor_id=actor_id,
                action=payload["action"],
                expected_revision=payload["expected_revision"],
                expected_digest=payload["expected_digest"],
                idempotency_key=context.idempotency_key or "",
                now=timezone.now(),
                requested_effective_to=effective_to,
            )
        except TaxPolicyConfirmationConflictError:
            raise CapabilityError("CONFLICT", "The Tax Policy changed; validate it again before confirmation.")
        except TaxPolicyConfirmationError:
            raise CapabilityError("VALIDATION_ERROR", "The Tax Policy confirmation request is invalid.")
        return {
            "confirmation_id": result.confirmation_id,
            "action": result.action,
            "policy_version_id": result.policy_version_id,
            "expires_at": result.expires_at.isoformat(),
            "idempotency_key": context.idempotency_key,
        }

    return CapabilityDefinition(
        capability_id="tax_policy.prepare_lifecycle_confirmation",
        version="1.0.0",
        summary="Prepare a Tax Policy publication or retirement confirmation",
        description=(
            "Prepare a short-lived, actor- and tenant-bound confirmation challenge. "
            "This does not publish or retire the policy."
        ),
        input_schema=INPUT_PREPARE_SCHEMA,
        output_schema=OUTPUT_PREPARE_SCHEMA,
        handler=handler,
        allowed_actor_types=_MEMBER_ACTORS,
        tenant_mode=TenantMode.REQUIRED,
        effect=Effect.WRITE,
        risk=Risk.MEDIUM,
        required_scopes=_REQUIRED_PERMISSION,
        confirmation=ConfirmationMode.NONE,
        idempotency=IdempotencyMode.REQUIRED,
        data_classification="confidential",
        allowed_disclosure_purposes=_DISCLOSURE_PURPOSE,
        rate_limit_class="restaurant_tax_policy_write",
        availability=Availability.IMPLEMENTED,
    )


def build_execute_tax_policy_confirmation_capability(
    *, use_case: ExecuteTaxPolicyConfirmation | None = None,
) -> CapabilityDefinition:
    execute = use_case or execute_tax_policy_confirmation()

    def handler(payload: Mapping[str, Any], context) -> Mapping[str, Any]:
        business_id = _trusted_positive_id(context.tenant.business_id, label="business")
        actor_id = _trusted_positive_id(context.actor.actor_id, label="actor")
        evidence = context.confirmation
        if (
            evidence is None
            or not evidence.matches(
                capability_id="tax_policy.execute_lifecycle_confirmation",
                version="1.0.0",
                input_digest=payload_digest(payload),
                actor=context.actor,
                tenant=context.tenant,
            )
            or evidence.verified_by_actor_id != context.actor.actor_id
        ):
            raise CapabilityError(
                "CONFIRMATION_REQUIRED",
                "An authenticated EatHub confirmation is required before Tax Policy can change.",
            )
        try:
            result = execute.execute(
                business_id=business_id,
                actor_id=actor_id,
                action=payload["action"],
                confirmation_id=payload["confirmation_id"],
                now=timezone.now(),
            )
        except TaxPolicyConfirmationConflictError:
            raise CapabilityError("CONFLICT", "The Tax Policy confirmation is expired or no longer current.")
        except TaxPolicyConfirmationError:
            raise CapabilityError("VALIDATION_ERROR", "The Tax Policy confirmation request is invalid.")
        return {
            "policy_version_id": result.policy_version_id,
            "business_id": result.business_id,
            "action": result.action,
            "status": result.status,
            "revision": result.revision,
            "effective_from": result.effective_from.isoformat(),
            "effective_to": result.effective_to.isoformat() if result.effective_to else None,
            "replayed": result.replayed,
        }

    return CapabilityDefinition(
        capability_id="tax_policy.execute_lifecycle_confirmation",
        version="1.0.0",
        summary="Execute a confirmed Tax Policy publication or retirement",
        description=(
            "Execute a previously prepared Tax Policy lifecycle challenge after "
            "explicit actor confirmation. The server rechecks the challenge, "
            "current membership, permission, revision and policy digest."
        ),
        input_schema=INPUT_EXECUTE_SCHEMA,
        output_schema=OUTPUT_EXECUTE_SCHEMA,
        handler=handler,
        allowed_actor_types=_MEMBER_ACTORS,
        tenant_mode=TenantMode.REQUIRED,
        effect=Effect.WRITE,
        risk=Risk.HIGH,
        required_scopes=_REQUIRED_PERMISSION,
        confirmation=ConfirmationMode.EXPLICIT_USER,
        idempotency=IdempotencyMode.SERVER_DEDUPLICATED,
        data_classification="confidential",
        allowed_disclosure_purposes=_DISCLOSURE_PURPOSE,
        rate_limit_class="restaurant_tax_policy_write",
        availability=Availability.IMPLEMENTED,
    )


def register_tax_policy_lifecycle_capabilities(
    registry: CapabilityRegistry | None = None,
    *,
    prepare_use_case: PrepareTaxPolicyConfirmation | None = None,
    execute_use_case: ExecuteTaxPolicyConfirmation | None = None,
) -> CapabilityRegistry:
    """Explicitly register the two lifecycle operations; no import side effects."""
    target = registry or CapabilityRegistry()
    target.register(
        build_prepare_tax_policy_confirmation_capability(use_case=prepare_use_case)
    )
    target.register(
        build_execute_tax_policy_confirmation_capability(use_case=execute_use_case)
    )
    return target
