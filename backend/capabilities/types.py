from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any, Mapping


class ActorType(StrEnum):
    ANONYMOUS_CUSTOMER = "anonymous_customer"
    CUSTOMER = "customer"
    RESTAURANT_MEMBER = "restaurant_member"
    PLATFORM_OPERATOR = "platform_operator"
    SYSTEM = "system"


class TenantMode(StrEnum):
    PUBLIC = "public"
    REQUIRED = "required"
    TABLE_SESSION = "table_session"
    PLATFORM = "platform"


class Effect(StrEnum):
    READ = "read"
    WRITE = "write"


class Risk(StrEnum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    CRITICAL = "critical"


class ConfirmationMode(StrEnum):
    NONE = "none"
    EXPLICIT_USER = "explicit_user"
    OPERATOR = "operator"


class IdempotencyMode(StrEnum):
    NOT_APPLICABLE = "not_applicable"
    REQUIRED = "required"
    SERVER_DEDUPLICATED = "server_deduplicated"


class GuestWriteMode(StrEnum):
    """Explicit opt-in for bounded database-only writes under a TableSession lock."""

    DISABLED = "disabled"
    DATABASE_ONLY = "database_only"


class Availability(StrEnum):
    PROPOSED = "proposed"
    CONFIRMATION_ONLY = "confirmation_only"
    IMPLEMENTED = "implemented"
    DEPRECATED = "deprecated"
    DISABLED = "disabled"


@dataclass(frozen=True)
class ActorContext:
    actor_type: ActorType
    actor_id: str | None = None
    permissions: frozenset[str] = field(default_factory=frozenset)


@dataclass(frozen=True)
class TenantContext:
    business_id: str | None = None
    table_session_id: str | None = None


@dataclass(frozen=True)
class OperationEvidence:
    """Trusted, adapter-verified evidence bound to one exact operation payload."""

    capability_id: str
    version: str
    input_digest: str
    actor_id: str
    business_id: str | None = None
    table_session_id: str | None = None
    verified_by_actor_id: str | None = None
    expected_current_role_id: int | None = None
    expected_membership_active: bool | None = None

    def matches(self, *, capability_id: str, version: str, input_digest: str,
                actor: ActorContext, tenant: TenantContext) -> bool:
        return (
            self.capability_id == capability_id
            and self.version == version
            and self.input_digest == input_digest
            and bool(actor.actor_id)
            and self.actor_id == actor.actor_id
            and self.business_id == tenant.business_id
            and self.table_session_id == tenant.table_session_id
        )


@dataclass(frozen=True)
class ExecutionContext:
    """Server-resolved context. Adapters must never populate it from model arguments."""

    actor: ActorContext
    tenant: TenantContext
    channel: str
    disclosure_purpose: str | None
    request_id: str
    correlation_id: str
    idempotency_key: str | None = None
    consent: OperationEvidence | None = None
    confirmation: OperationEvidence | None = None


class CapabilityError(Exception):
    def __init__(self, code: str, message: str, *, retryable: bool = False,
                 details: tuple[dict[str, str], ...] = ()):
        super().__init__(message)
        self.code = code
        self.message = message
        self.retryable = retryable
        self.details = details[:50]

    def as_dict(self, *, correlation_id: str) -> dict[str, Any]:
        error: dict[str, Any] = {
            "code": self.code,
            "message": self.message,
            "retryable": self.retryable,
            "correlation_id": correlation_id,
        }
        if self.details:
            error["details"] = list(self.details)
        return {"error": error}


def payload_digest(payload: Mapping[str, Any]) -> str:
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


CAPABILITY_ID_PATTERN = re.compile(r"^[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*)+$")
SEMVER_PATTERN = re.compile(r"^(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)$")
