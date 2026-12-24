from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Callable, Mapping, Protocol

from capabilities.registry import CapabilityDefinition
from capabilities.types import ExecutionContext


@dataclass(frozen=True)
class InvocationAuditEvent:
    capability_id: str
    version: str
    actor_type: str
    actor_id: str | None
    business_id: str | None
    channel: str
    request_id: str
    correlation_id: str
    outcome: str
    occurred_at: datetime


class AuditSink(Protocol):
    def record(self, event: InvocationAuditEvent) -> None: ...


class RateLimiter(Protocol):
    def check(self, *, rate_limit_class: str, context: ExecutionContext) -> None: ...


class IdempotencyStore(Protocol):
    def execute_once(self, *, scope: str, key: str, fingerprint: str,
                     operation: Callable[[], Mapping[str, Any]]) -> Mapping[str, Any]: ...

    def get_completed_result(self, *, scope: str, key: str,
                             fingerprint: str) -> Mapping[str, Any] | None: ...


def audit_event(definition: CapabilityDefinition, context: ExecutionContext,
                outcome: str) -> InvocationAuditEvent:
    return InvocationAuditEvent(
        capability_id=definition.capability_id,
        version=definition.version,
        actor_type=context.actor.actor_type.value,
        actor_id=context.actor.actor_id,
        business_id=context.tenant.business_id,
        channel=context.channel,
        request_id=context.request_id,
        correlation_id=context.correlation_id,
        outcome=outcome,
        occurred_at=datetime.now(timezone.utc),
    )


class AtomicUnitOfWork(Protocol):
    """Run a callback inside the same durable transaction as related writes."""

    def run(self, operation: Callable[[], Any]) -> Any: ...
