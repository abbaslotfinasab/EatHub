"""Django-backed CapabilityDispatcher composition with mandatory guest lifecycle guard."""
from __future__ import annotations

from capabilities.django_adapters import DjangoAtomicUnitOfWork, DjangoAuditSink, DjangoIdempotencyStore
from capabilities.dispatcher import CapabilityDispatcher
from capabilities.policy import CapabilityPolicy
from capabilities.redis_rate_limiter import build_redis_rate_limiter
from capabilities.schema_validation import JsonSchema202012Validator
from table_context.infrastructure.guest_invocation_guard_runtime import (
    build_guest_table_session_invocation_guard,
)


def build_django_capability_dispatcher(*, registry, rate_limiter=None, validator=None):
    """Build the canonical dispatcher with durable adapters and guest guard."""
    return CapabilityDispatcher(
        registry=registry,
        validator=validator or JsonSchema202012Validator(),
        policy=CapabilityPolicy(),
        audit_sink=DjangoAuditSink(),
        rate_limiter=rate_limiter or build_redis_rate_limiter(),
        idempotency_store=DjangoIdempotencyStore(),
        atomic_unit_of_work=DjangoAtomicUnitOfWork(),
        guest_invocation_guard=build_guest_table_session_invocation_guard(),
    )
