from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any, Mapping

from capabilities.policy import CapabilityPolicy
from capabilities.ports import AuditSink, IdempotencyStore, RateLimiter, audit_event
from capabilities.registry import CapabilityRegistry
from capabilities.schema_validation import SchemaValidator
from capabilities.types import (
    ActorType, Availability, CapabilityError, ConfirmationMode, Effect, IdempotencyMode,
    TenantMode, ExecutionContext, payload_digest,
)


@dataclass(frozen=True)
class CapabilityResult:
    data: Mapping[str, Any]
    meta: Mapping[str, str]


def _enforce_payload_limits(payload: Mapping[str, Any]) -> None:
    try:
        encoded = json.dumps(payload, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
    except (TypeError, ValueError):
        raise CapabilityError("VALIDATION_ERROR", "Capability input must contain JSON-compatible values.")
    if len(encoded.encode("utf-8")) > 65536:
        raise CapabilityError("VALIDATION_ERROR", "Capability input exceeds the allowed size.")

    def check_depth(value: Any, depth: int = 0) -> None:
        if depth > 16:
            raise CapabilityError("VALIDATION_ERROR", "Capability input exceeds the allowed nesting depth.")
        if isinstance(value, Mapping):
            for child in value.values():
                check_depth(child, depth + 1)
        elif isinstance(value, (list, tuple)):
            for child in value:
                check_depth(child, depth + 1)

    check_depth(payload)


def _idempotency_scope(definition, context: ExecutionContext) -> str:
    return (
        f"{definition.capability_id}@{definition.version}:"
        f"{context.actor.actor_id or context.actor.actor_type.value}:"
        f"{context.tenant.business_id or 'public'}:"
        f"{context.tenant.table_session_id or 'no-session'}"
    )


class CapabilityDispatcher:
    """Single execution path shared by future REST, MCP, bot and CLI adapters."""

    def __init__(self, *, registry: CapabilityRegistry, validator: SchemaValidator,
                 policy: CapabilityPolicy, audit_sink: AuditSink | None,
                 rate_limiter: RateLimiter | None,
                 idempotency_store: IdempotencyStore | None = None,
                 atomic_unit_of_work=None, guest_invocation_guard=None):
        self._registry = registry
        self._validator = validator
        self._policy = policy
        self._audit_sink = audit_sink
        self._rate_limiter = rate_limiter
        self._idempotency_store = idempotency_store
        self._atomic_unit_of_work = atomic_unit_of_work
        self._guest_invocation_guard = guest_invocation_guard

    def resolve_definition(self, *, capability_id: str, version: str):
        """Resolve an exact capability contract for trusted orchestration adapters."""
        return self._registry.resolve(capability_id, version)

    def prepare_confirmation_request(
        self,
        *,
        capability_id: str,
        version: str,
        input_data: Mapping[str, Any],
        context: ExecutionContext,
    ):
        """Validate a confirmation-only write without executing its handler.

        The capability must provide a pure preflight handler so transition-
        specific authorization is checked before a confirmation challenge is
        created. The returned payload is normalized but not mutated.
        """
        definition = self._registry.resolve(capability_id, version)
        if (
            definition.availability != Availability.CONFIRMATION_ONLY
            or definition.effect != Effect.WRITE
            or definition.confirmation == ConfirmationMode.NONE
            or definition.preflight_handler is None
        ):
            raise CapabilityError(
                "CONFIRMATION_NOT_AVAILABLE",
                "This capability has no reviewed confirmation-only execution path.",
            )
        if not context.request_id or not context.correlation_id or not context.channel:
            raise CapabilityError("INVOCATION_CONTEXT_INVALID", "Trusted invocation metadata is incomplete.")
        if not isinstance(input_data, Mapping):
            raise CapabilityError("VALIDATION_ERROR", "Capability input must be an object.")
        _enforce_payload_limits(input_data)
        normalized_input = dict(input_data)
        self._validator.validate(normalized_input, definition.input_schema)
        self._policy.authorize(
            definition,
            context,
            normalized_input,
            require_confirmation=False,
            allow_confirmation_only=True,
            require_idempotency=False,
        )
        definition.preflight_handler(normalized_input, context)
        if self._rate_limiter is None:
            raise CapabilityError(
                "RATE_LIMIT_BACKEND_UNAVAILABLE",
                "Capability execution is temporarily unavailable.",
                retryable=True,
            )
        self._rate_limiter.check(
            rate_limit_class=definition.rate_limit_class,
            context=context,
        )
        if self._audit_sink is None:
            raise CapabilityError(
                "AUDIT_BACKEND_UNAVAILABLE",
                "Capability execution is temporarily unavailable.",
                retryable=True,
            )
        if self._idempotency_store is None:
            raise CapabilityError(
                "IDEMPOTENCY_BACKEND_UNAVAILABLE",
                "Capability execution is temporarily unavailable.",
                retryable=True,
            )
        if self._atomic_unit_of_work is None:
            raise CapabilityError(
                "AUDIT_TRANSACTION_UNAVAILABLE",
                "Capability execution is temporarily unavailable.",
                retryable=True,
            )
        return definition, normalized_input

    def record_confirmation_pending(
        self,
        *,
        definition,
        context: ExecutionContext,
    ) -> None:
        """Record that an authenticated MCP caller received a pending challenge."""
        if self._audit_sink is None:
            raise CapabilityError(
                "AUDIT_BACKEND_UNAVAILABLE",
                "Capability execution is temporarily unavailable.",
                retryable=True,
            )
        self._audit_sink.record(audit_event(definition, context, "confirmation_pending"))

    def record_failure(self, *, definition, context: ExecutionContext, error: Exception) -> None:
        """Persist a failure after an enclosing transaction has rolled back."""
        if self._audit_sink is None:
            raise CapabilityError(
                "AUDIT_BACKEND_UNAVAILABLE",
                "Capability execution is temporarily unavailable.",
                retryable=True,
            )
        denied_codes = {
            "ACTOR_NOT_ALLOWED", "TENANT_CONTEXT_INVALID", "PERMISSION_DENIED",
            "CONSENT_REQUIRED", "CONFIRMATION_REQUIRED", "CAPABILITY_DISABLED",
            "DISCLOSURE_PURPOSE_NOT_ALLOWED", "RISK_POLICY_INVALID",
            "CONFIRMATION_ACTOR_MISMATCH", "CONFIRMATION_BINDING_MISMATCH",
            "CONFIRMATION_EXPIRED", "CONFIRMATION_CHALLENGE_INVALID",
            "CONFIRMATION_CHALLENGE_UNAVAILABLE", "CONFIRMATION_CONTEXT_INVALID",
        }
        outcome = "denied" if isinstance(error, CapabilityError) and error.code in denied_codes else "failed"
        self._audit_sink.record(audit_event(definition, context, outcome))

    def _replay_completed_for_consumed_challenge(
        self,
        *,
        capability_id: str,
        version: str,
        input_data: Mapping[str, Any],
        context: ExecutionContext,
    ) -> CapabilityResult | None:
        """Return a previously committed result after rechecking current authorization.

        This path deliberately skips only the confirmation-evidence predicate.
        The caller must already have locked and validated a consumed challenge
        bound to this exact actor, tenant, capability, payload and idempotency key.
        """
        definition = self._registry.resolve(capability_id, version)
        if definition.confirmation.value == "none" or definition.effect != Effect.WRITE:
            raise CapabilityError(
                "CONFIRMATION_REPLAY_NOT_APPLICABLE",
                "Committed confirmation replay is not applicable to this capability.",
            )
        if not context.request_id or not context.correlation_id or not context.channel:
            raise CapabilityError("INVOCATION_CONTEXT_INVALID", "Trusted invocation metadata is incomplete.")
        if not isinstance(input_data, Mapping):
            raise CapabilityError("VALIDATION_ERROR", "Capability input must be an object.")
        _enforce_payload_limits(input_data)
        normalized_input = dict(input_data)
        self._validator.validate(normalized_input, definition.input_schema)
        self._policy.authorize(
            definition, context, normalized_input, require_confirmation=False,
            allow_confirmation_only=True,
        )
        if self._rate_limiter is None:
            raise CapabilityError(
                "RATE_LIMIT_BACKEND_UNAVAILABLE",
                "Capability execution is temporarily unavailable.",
                retryable=True,
            )
        self._rate_limiter.check(rate_limit_class=definition.rate_limit_class, context=context)
        if self._audit_sink is None:
            raise CapabilityError(
                "AUDIT_BACKEND_UNAVAILABLE",
                "Capability execution is temporarily unavailable.",
                retryable=True,
            )
        if self._idempotency_store is None or not hasattr(self._idempotency_store, "get_completed_result"):
            raise CapabilityError(
                "IDEMPOTENCY_BACKEND_UNAVAILABLE",
                "Capability execution is temporarily unavailable.",
                retryable=True,
            )
        key = context.idempotency_key or context.request_id
        result = self._idempotency_store.get_completed_result(
            scope=_idempotency_scope(definition, context),
            key=key,
            fingerprint=payload_digest(normalized_input),
        )
        if result is None:
            return None
        self._audit_sink.record(audit_event(definition, context, "success"))
        return CapabilityResult(
            data=result,
            meta={
                "capability": definition.capability_id,
                "version": definition.version,
                "request_id": context.request_id,
                "correlation_id": context.correlation_id,
            },
        )

    def invoke(self, *, capability_id: str, version: str,
               input_data: Mapping[str, Any], context: ExecutionContext) -> CapabilityResult:
        definition = self._registry.resolve(capability_id, version)
        if not context.request_id or not context.correlation_id or not context.channel:
            raise CapabilityError("INVOCATION_CONTEXT_INVALID", "Trusted invocation metadata is incomplete.")
        if not isinstance(input_data, Mapping):
            raise CapabilityError("VALIDATION_ERROR", "Capability input must be an object.")

        try:
            _enforce_payload_limits(input_data)
            normalized_input = dict(input_data)
            self._validator.validate(normalized_input, definition.input_schema)
            self._policy.authorize(definition, context, normalized_input)
            if self._rate_limiter is None:
                raise CapabilityError("RATE_LIMIT_BACKEND_UNAVAILABLE", "Capability execution is temporarily unavailable.", retryable=True)
            self._rate_limiter.check(rate_limit_class=definition.rate_limit_class, context=context)
            if self._audit_sink is None:
                raise CapabilityError("AUDIT_BACKEND_UNAVAILABLE", "Capability execution is temporarily unavailable.", retryable=True)

            def execute() -> Mapping[str, Any]:
                def run_handler() -> Mapping[str, Any]:
                    output = definition.handler(normalized_input, context)
                    if not isinstance(output, Mapping):
                        raise CapabilityError("INTERNAL_ERROR", "Capability returned an invalid result.")
                    _enforce_payload_limits(output)
                    self._validator.validate(output, definition.output_schema)
                    return output

                if (
                    definition.tenant_mode == TenantMode.TABLE_SESSION
                    and context.actor.actor_type == ActorType.ANONYMOUS_CUSTOMER
                ):
                    # Guest table-session execution must be a bounded read under
                    # lifecycle locks. Writes need a separate transactional
                    # command/outbox design and are deliberately not enabled.
                    if definition.effect != Effect.READ:
                        raise CapabilityError(
                            "GUEST_WRITE_NOT_SUPPORTED",
                            "Guest write capabilities are not available.",
                        )
                    if self._guest_invocation_guard is None:
                        raise CapabilityError(
                            "GUEST_CONTEXT_GUARD_UNAVAILABLE",
                            "Capability execution is temporarily unavailable.",
                            retryable=True,
                        )
                    return self._guest_invocation_guard.execute(
                        context=context, operation=run_handler,
                    )
                return run_handler()

            if definition.effect == Effect.WRITE or definition.idempotency != IdempotencyMode.NOT_APPLICABLE:
                if self._idempotency_store is None:
                    raise CapabilityError("IDEMPOTENCY_BACKEND_UNAVAILABLE", "Capability execution is temporarily unavailable.", retryable=True)
                key = context.idempotency_key or context.request_id
                scope = _idempotency_scope(definition, context)
                if self._atomic_unit_of_work is None:
                    raise CapabilityError(
                        "AUDIT_TRANSACTION_UNAVAILABLE",
                        "Capability execution is temporarily unavailable.",
                        retryable=True,
                    )

                def execute_and_audit():
                    result = self._idempotency_store.execute_once(
                        scope=scope, key=key,
                        fingerprint=payload_digest(normalized_input), operation=execute,
                    )
                    # Includes both first execution and idempotent replay. The
                    # audit row and idempotency result commit or roll back together.
                    self._audit_sink.record(audit_event(definition, context, "success"))
                    return result

                output = self._atomic_unit_of_work.run(execute_and_audit)
            else:
                output = execute()
                self._audit_sink.record(audit_event(definition, context, "success"))

            return CapabilityResult(
                data=output,
                meta={
                    "capability": definition.capability_id,
                    "version": definition.version,
                    "request_id": context.request_id,
                    "correlation_id": context.correlation_id,
                },
            )
        except CapabilityError as error:
            if self._audit_sink is not None:
                self._audit_sink.record(audit_event(definition, context, "denied" if error.code in {
                    "ACTOR_NOT_ALLOWED", "TENANT_CONTEXT_INVALID", "PERMISSION_DENIED",
                    "CONSENT_REQUIRED", "CONFIRMATION_REQUIRED", "CAPABILITY_DISABLED",
                    "DISCLOSURE_PURPOSE_NOT_ALLOWED", "RISK_POLICY_INVALID",
                } else "failed"))
            raise
        except Exception as error:
            if self._audit_sink is not None:
                self._audit_sink.record(audit_event(definition, context, "failed"))
            raise CapabilityError("INTERNAL_ERROR", "The capability could not be completed.", retryable=True) from error
