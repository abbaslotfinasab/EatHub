from __future__ import annotations

import json
from collections.abc import Callable, Mapping
from typing import Any

from django.db import transaction
from django.utils import timezone

from capabilities.models import AuditEvent, IdempotencyRecord
from capabilities.ports import InvocationAuditEvent
from capabilities.types import CapabilityError


class DjangoAuditSink:
    """Persist invocation audit events in the application's primary database."""

    def record(self, event: InvocationAuditEvent) -> None:
        AuditEvent.objects.create(
            capability_id=event.capability_id,
            capability_version=event.version,
            actor_type=event.actor_type,
            actor_id=event.actor_id,
            business_id=event.business_id,
            channel=event.channel,
            request_id=event.request_id,
            correlation_id=event.correlation_id,
            outcome=event.outcome,
            occurred_at=event.occurred_at,
        )


class DjangoAtomicUnitOfWork:
    """Couple domain writes, idempotency results and success audit in one DB transaction."""

    def run(self, operation: Callable[[], Any]) -> Any:
        with transaction.atomic():
            return operation()


class DjangoIdempotencyStore:
    """Execute and persist a JSON result exactly once per scope/key pair.

    The callback runs inside the same database transaction that stores its
    result. It must be bounded database work only: no network calls, messaging,
    LLM requests, POS calls, or other irreversible external side effects.
    """

    def get_completed_result(
        self,
        *,
        scope: str,
        key: str,
        fingerprint: str,
    ) -> Mapping[str, Any] | None:
        """Read a committed result without creating or mutating idempotency state.

        Used only by the confirmation retry path after it has locked and
        validated the consumed challenge. An absent or incomplete record is
        never permission to execute the operation again.
        """
        if not scope or len(scope) > 512 or not key or len(key) > 255:
            raise CapabilityError(
                "IDEMPOTENCY_KEY_INVALID",
                "The idempotency scope or key is invalid.",
            )
        if not isinstance(fingerprint, str) or len(fingerprint) != 64:
            raise CapabilityError(
                "IDEMPOTENCY_FINGERPRINT_INVALID",
                "The idempotency fingerprint is invalid.",
            )

        record = IdempotencyRecord.objects.filter(
            scope=scope,
            key=key,
        ).only("fingerprint", "result", "completed_at").first()
        if record is None:
            return None
        if record.fingerprint != fingerprint:
            raise CapabilityError(
                "IDEMPOTENCY_CONFLICT",
                "The idempotency key was reused with a different request.",
            )
        if record.completed_at is None:
            raise CapabilityError(
                "IDEMPOTENCY_STATE_INVALID",
                "The previous operation has an incomplete idempotency record.",
                retryable=True,
            )
        if not isinstance(record.result, dict):
            raise CapabilityError(
                "IDEMPOTENCY_RESULT_INVALID",
                "The stored idempotency result is unavailable.",
                retryable=True,
            )
        return record.result

    def execute_once(
        self,
        *,
        scope: str,
        key: str,
        fingerprint: str,
        operation: Callable[[], Mapping[str, Any]],
    ) -> Mapping[str, Any]:
        if not scope or len(scope) > 512 or not key or len(key) > 255:
            raise CapabilityError(
                "IDEMPOTENCY_KEY_INVALID",
                "The idempotency scope or key is invalid.",
            )
        if len(fingerprint) != 64:
            raise CapabilityError(
                "IDEMPOTENCY_FINGERPRINT_INVALID",
                "The idempotency fingerprint is invalid.",
            )

        with transaction.atomic():
            record, _created = IdempotencyRecord.objects.get_or_create(
                scope=scope,
                key=key,
                defaults={"fingerprint": fingerprint},
            )
            record = IdempotencyRecord.objects.select_for_update().get(pk=record.pk)

            if record.fingerprint != fingerprint:
                raise CapabilityError(
                    "IDEMPOTENCY_CONFLICT",
                    "The idempotency key was reused with a different request.",
                )
            if record.completed_at is not None:
                if not isinstance(record.result, dict):
                    raise CapabilityError(
                        "IDEMPOTENCY_RESULT_INVALID",
                        "The stored idempotency result is unavailable.",
                        retryable=True,
                    )
                return record.result
            if not _created:
                # A committed incomplete row should never be produced by this
                # adapter. Treat it as an integrity anomaly, never re-execute.
                raise CapabilityError(
                    "IDEMPOTENCY_STATE_INVALID",
                    "The previous operation has an incomplete idempotency record.",
                    retryable=True,
                )

            result = operation()
            if not isinstance(result, Mapping):
                raise CapabilityError(
                    "IDEMPOTENCY_RESULT_INVALID",
                    "The operation returned an invalid idempotency result.",
                )
            normalized = dict(result)
            try:
                json.dumps(normalized, ensure_ascii=False, allow_nan=False)
            except (TypeError, ValueError) as exc:
                raise CapabilityError(
                    "IDEMPOTENCY_RESULT_INVALID",
                    "The operation returned a non-JSON result.",
                ) from exc

            record.result = normalized
            record.completed_at = timezone.now()
            record.save(update_fields=("result", "completed_at"))
            return normalized
