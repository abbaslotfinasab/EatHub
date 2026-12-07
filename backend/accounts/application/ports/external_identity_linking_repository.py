"""Persistence boundary for external-identity link lifecycle operations.

Implementations must use database transactions and PostgreSQL constraints;
application-level pre-checks are not sufficient for uniqueness or one-time use.
"""
from datetime import datetime
from typing import Protocol

from accounts.domain.external_identity import ExternalIdentityRecord
from accounts.domain.external_identity_link_challenge import (
    ExternalIdentityLinkChallenge,
)
from accounts.domain.value_objects.external_identity_key import ExternalIdentityKey


class ExternalIdentityLinkingRepository(Protocol):
    """Own atomic challenge consumption and identity lifecycle persistence."""

    def create_challenge(
        self, *, challenge: ExternalIdentityLinkChallenge
    ) -> None:
        """Persist a digest-only challenge; never persist its raw secret."""
        ...

    def complete_link(
        self,
        *,
        challenge_digest: str,
        user_id: int,
        provider_namespace: str,
        key: ExternalIdentityKey,
        now: datetime,
        verified_at: datetime,
    ) -> ExternalIdentityRecord:
        """Atomically consume a matching live challenge and link the identity.

        The transaction must verify challenge digest, initiating user,
        provider namespace, expiry and unused state. It must then create a
        verified mapping or reactivate a revoked mapping owned by the same
        user. A key reserved by another user must fail generically. The
        database unique constraint is the final concurrency arbiter.
        """
        ...

    def revoke_owned(
        self,
        *,
        key: ExternalIdentityKey,
        user_id: int,
        revoked_at: datetime,
    ) -> ExternalIdentityRecord | None:
        """Revoke only the caller's mapping; return None for non-owned/missing."""
        ...

    def list_for_user(
        self, *, user_id: int
    ) -> tuple[ExternalIdentityRecord, ...]:
        """List retained mappings for the canonical user, including tombstones."""
        ...
