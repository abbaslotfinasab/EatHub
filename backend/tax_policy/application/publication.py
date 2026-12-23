"""Confirmed publication and retirement use cases.

Preparation never changes policy lifecycle state. Execution consumes one
actor-bound challenge atomically with the lifecycle transition and audit event.
"""
import hashlib
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Protocol


class TaxPolicyConfirmationError(Exception):
    """The requested confirmation cannot be prepared or executed."""


class TaxPolicyConfirmationConflictError(TaxPolicyConfirmationError):
    """The challenge, policy revision, or digest is no longer current."""


@dataclass(frozen=True)
class PreparedTaxPolicyConfirmation:
    challenge: str
    action: str
    policy_version_id: int
    expires_at: datetime


@dataclass(frozen=True)
class ExecutedTaxPolicyConfirmation:
    policy_version_id: int
    business_id: int
    action: str
    status: str
    revision: int
    effective_from: datetime
    effective_to: datetime | None
    replayed: bool = False


class TaxPolicyPublicationRepository(Protocol):
    def prepare_confirmation(
        self, *, business_id: int, policy_version_id: int, actor_id: int,
        action: str, expected_revision: int, expected_digest: str,
        idempotency_key_digest: str, requested_effective_to: datetime | None,
        now: datetime, expires_at: datetime,
    ) -> PreparedTaxPolicyConfirmation: ...

    def execute_confirmation(
        self, *, business_id: int, actor_id: int, action: str,
        challenge_digest: str, idempotency_key_digest: str, now: datetime,
    ) -> ExecutedTaxPolicyConfirmation: ...


class PrepareTaxPolicyConfirmation:
    TTL = timedelta(minutes=5)
    ACTIONS = frozenset(("publish", "retire"))

    def __init__(self, repository: TaxPolicyPublicationRepository) -> None:
        self._repository = repository

    def execute(
        self, *, business_id: int, policy_version_id: int, actor_id: int,
        action: str, expected_revision: int, expected_digest: str,
        idempotency_key: str, now: datetime,
        requested_effective_to: datetime | None = None,
    ) -> PreparedTaxPolicyConfirmation:
        if action not in self.ACTIONS:
            raise TaxPolicyConfirmationError("Unsupported Tax Policy lifecycle action.")
        if now.utcoffset() is None:
            raise TaxPolicyConfirmationError("now must be timezone-aware.")
        if not isinstance(expected_revision, int) or isinstance(expected_revision, bool) or expected_revision < 1:
            raise TaxPolicyConfirmationError("expected_revision must be a positive integer.")
        if not isinstance(expected_digest, str) or len(expected_digest) != 64 or any(
            char not in "0123456789abcdef" for char in expected_digest
        ):
            raise TaxPolicyConfirmationError("A lowercase SHA-256 expected_digest is required.")
        if not isinstance(idempotency_key, str) or not idempotency_key.strip() or len(idempotency_key) > 200:
            raise TaxPolicyConfirmationError("A non-empty idempotency_key of at most 200 characters is required.")
        if action == "publish" and requested_effective_to is not None:
            raise TaxPolicyConfirmationError("Publish uses the draft's configured effective_to.")
        if action == "retire":
            if not isinstance(requested_effective_to, datetime) or requested_effective_to.utcoffset() is None:
                raise TaxPolicyConfirmationError("Retirement requires an explicit timezone-aware effective_to.")
        return self._repository.prepare_confirmation(
            business_id=business_id, policy_version_id=policy_version_id,
            actor_id=actor_id, action=action, expected_revision=expected_revision,
            expected_digest=expected_digest,
            idempotency_key_digest=hashlib.sha256(idempotency_key.strip().encode()).hexdigest(),
            requested_effective_to=requested_effective_to, now=now,
            expires_at=now + self.TTL,
        )


class ExecuteTaxPolicyConfirmation:
    def __init__(self, repository: TaxPolicyPublicationRepository) -> None:
        self._repository = repository

    def execute(
        self, *, business_id: int, actor_id: int, action: str,
        challenge: str, idempotency_key: str, now: datetime,
    ) -> ExecutedTaxPolicyConfirmation:
        if action not in PrepareTaxPolicyConfirmation.ACTIONS:
            raise TaxPolicyConfirmationError("Unsupported Tax Policy lifecycle action.")
        if now.utcoffset() is None:
            raise TaxPolicyConfirmationError("now must be timezone-aware.")
        if not isinstance(challenge, str) or len(challenge) < 32 or len(challenge) > 256:
            raise TaxPolicyConfirmationError("A valid confirmation challenge is required.")
        if not isinstance(idempotency_key, str) or not idempotency_key.strip() or len(idempotency_key) > 200:
            raise TaxPolicyConfirmationError("A non-empty idempotency_key of at most 200 characters is required.")
        return self._repository.execute_confirmation(
            business_id=business_id, actor_id=actor_id, action=action,
            challenge_digest=hashlib.sha256(challenge.encode()).hexdigest(),
            idempotency_key_digest=hashlib.sha256(idempotency_key.strip().encode()).hexdigest(),
            now=now,
        )
