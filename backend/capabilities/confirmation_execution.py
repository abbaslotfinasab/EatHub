"""Atomic execution adapter for EatHub-owned confirmation challenges.

The challenge row lock, one-time consumption, canonical capability dispatch,
domain write, idempotency result and success audit share one PostgreSQL
transaction. A consumed challenge may only replay the already-committed result
for the exact same actor, tenant, capability, payload and idempotency key.
"""
from __future__ import annotations

from dataclasses import replace
from typing import Any, Mapping

from django.db import transaction

from capabilities.confirmation import ConfirmationEvidenceService
from capabilities.models import ConfirmationChallenge
from capabilities.dispatcher import CapabilityDispatcher, CapabilityResult
from capabilities.types import (
    CapabilityError,
    ConfirmationMode,
    Effect,
    ExecutionContext,
    payload_digest,
)


class DjangoConfirmationExecutor:
    """Execute a confirmed capability with atomic consume/write/replay semantics."""

    def __init__(self, *, evidence_service: ConfirmationEvidenceService | None = None):
        self._evidence_service = evidence_service or ConfirmationEvidenceService()

    def execute(
        self,
        *,
        dispatcher: CapabilityDispatcher,
        locator: str,
        capability_id: str,
        version: str,
        input_data: Mapping[str, Any],
        context: ExecutionContext,
    ) -> CapabilityResult:
        definition = dispatcher.resolve_definition(
            capability_id=capability_id,
            version=version,
        )
        try:
            if definition.confirmation == ConfirmationMode.NONE or definition.effect != Effect.WRITE:
                raise CapabilityError(
                    "CONFIRMATION_EXECUTION_NOT_APPLICABLE",
                    "This execution path is only for confirmed write capabilities.",
                )
            if not isinstance(input_data, Mapping):
                raise CapabilityError("VALIDATION_ERROR", "Capability input must be an object.")
            if not context.idempotency_key:
                raise CapabilityError(
                    "IDEMPOTENCY_KEY_REQUIRED",
                    "A stable idempotency key is required for confirmed execution.",
                )
            if not context.actor.actor_id:
                raise CapabilityError(
                    "CONFIRMATION_CONTEXT_INVALID",
                    "A verified actor is required for confirmed execution.",
                )

            dispatch_input = dict(input_data)
            if capability_id == "employees.deactivate":
                expected_keys = {"membership_id", "_expected_membership_active", "_expected_current_role_id"}
                expected_active = dispatch_input.get("_expected_membership_active")
                expected_role_id = dispatch_input.get("_expected_current_role_id")
                if (
                    set(dispatch_input) != expected_keys
                    or type(dispatch_input.get("membership_id")) is not int
                    or dispatch_input["membership_id"] < 1
                    or type(expected_active) is not bool
                    or expected_active is not True
                    or type(expected_role_id) is not int
                    or expected_role_id < 1
                ):
                    raise CapabilityError(
                        "CONFIRMATION_BINDING_MISMATCH",
                        "The stored employee membership precondition is invalid.",
                    )
                dispatch_input.pop("_expected_membership_active")
                dispatch_input.pop("_expected_current_role_id")
            if capability_id == "employees.update_role":
                expected_keys = {"membership_id", "role_id", "_expected_current_role_id"}
                expected_role_id = dispatch_input.get("_expected_current_role_id")
                if (
                    set(dispatch_input) != expected_keys
                    or type(expected_role_id) is not int
                    or expected_role_id < 1
                ):
                    raise CapabilityError(
                        "CONFIRMATION_BINDING_MISMATCH",
                        "The stored employee role precondition is invalid.",
                    )
                dispatch_input.pop("_expected_current_role_id")
            digest = payload_digest(dispatch_input)
            with transaction.atomic():
                # This row lock serializes initial execution and retries using
                # the same challenge. A waiter sees CONSUMED only after the
                # first transaction commits its idempotency result.
                challenge = self._evidence_service.lock_challenge_for_execution(
                    locator=locator,
                )
                if (
                    not isinstance(challenge.execution_payload, Mapping)
                    or dict(challenge.execution_payload) != dict(input_data)
                    or not challenge.idempotency_key
                    or challenge.idempotency_key != context.idempotency_key
                ):
                    raise CapabilityError(
                        "CONFIRMATION_BINDING_MISMATCH",
                        "The stored confirmation payload does not match this execution.",
                    )
                if challenge.status == ConfirmationChallenge.Status.CONSUMED:
                    self._evidence_service.assert_consumed_binding(
                        challenge=challenge,
                        actor=context.actor,
                        tenant=context.tenant,
                        capability_id=capability_id,
                        version=version,
                        input_digest=digest,
                        idempotency_key=context.idempotency_key,
                    )
                    replay = dispatcher._replay_completed_for_consumed_challenge(
                        capability_id=capability_id,
                        version=version,
                        input_data=dispatch_input,
                        context=context,
                    )
                    if replay is None:
                        raise CapabilityError(
                            "CONFIRMATION_REPLAY_UNAVAILABLE",
                            "The consumed confirmation has no committed result to replay.",
                            retryable=True,
                        )
                    return replay

                evidence = self._evidence_service.consume_for_execution(
                    locator=locator,
                    actor=context.actor,
                    tenant=context.tenant,
                    capability_id=capability_id,
                    version=version,
                    input_digest=digest,
                    idempotency_key=context.idempotency_key,
                )
                confirmed_context = replace(context, confirmation=evidence)
                return dispatcher.invoke(
                    capability_id=capability_id,
                    version=version,
                    input_data=dispatch_input,
                    context=confirmed_context,
                )
        except Exception as error:
            # Dispatcher failure audit written inside the outer transaction is
            # rolled back with domain changes. Re-record only after rollback.
            try:
                dispatcher.record_failure(
                    definition=definition,
                    context=context,
                    error=error,
                )
            except Exception as audit_error:
                raise CapabilityError(
                    "AUDIT_BACKEND_UNAVAILABLE",
                    "The operation failed and its audit record could not be persisted.",
                    retryable=True,
                ) from audit_error
            raise

