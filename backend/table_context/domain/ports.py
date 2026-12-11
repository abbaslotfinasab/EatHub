"""Scalar-only persistence and transaction ports for table context.

The domain boundary deliberately exposes no Django models, QuerySets, request
objects, ORM exceptions, or framework-specific transaction primitives.
Every read/write that addresses a tenant-owned resource carries business_id.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Protocol


@dataclass(frozen=True)
class TableRecord:
    table_id: int
    business_id: int
    label: str
    is_active: bool
    business_is_active: bool


@dataclass(frozen=True)
class QrCredentialRecord:
    credential_id: int
    business_id: int
    table_id: int
    token_digest: str
    key_version: str
    issued_at: datetime
    revoked_at: datetime | None


@dataclass(frozen=True)
class TableSessionRecord:
    session_id: int
    business_id: int
    table_id: int
    credential_id: int
    token_digest: str | None
    key_version: str | None
    expires_at: datetime
    revoked_at: datetime | None


@dataclass(frozen=True)
class HandoffRecord:
    handoff_id: int
    business_id: int
    session_id: int
    code_digest: str
    key_version: str
    expires_at: datetime
    consumed_at: datetime | None


class TableRepository(Protocol):
    def get_for_tenant(self, *, business_id: int, table_id: int) -> TableRecord | None: ...

    def lock_for_tenant(self, *, business_id: int, table_id: int) -> TableRecord | None: ...

    def set_active(self, *, business_id: int, table_id: int, is_active: bool) -> None: ...


class QrCredentialRepository(Protocol):
    # The opaque QR digest is the sole bootstrap lookup allowed to discover a
    # tenant. All subsequent operations must carry the resolved business_id.
    def resolve_active_by_digest(
        self, *, token_digest: str
    ) -> QrCredentialRecord | None: ...

    def get_for_tenant(
        self, *, business_id: int, credential_id: int
    ) -> QrCredentialRecord | None: ...

    def get_active_by_digest(
        self, *, business_id: int, token_digest: str
    ) -> QrCredentialRecord | None: ...

    def lock_active_for_tenant(
        self, *, business_id: int, table_id: int, credential_id: int,
        token_digest: str
    ) -> QrCredentialRecord | None: ...

    def revoke_active_for_table(
        self, *, business_id: int, table_id: int, revoked_at: datetime
    ) -> int: ...

    def create(
        self, *, business_id: int, table_id: int, token_digest: str,
        key_version: str, issued_at: datetime, actor_id: int | None
    ) -> QrCredentialRecord | None: ...

    def revoke(
        self, *, business_id: int, credential_id: int, revoked_at: datetime
    ) -> bool: ...


class TableSessionRepository(Protocol):
    def create(
        self, *, business_id: int, credential_id: int,
        expires_at: datetime
    ) -> TableSessionRecord | None: ...

    def get_active_by_digest(
        self, *, business_id: int | None, token_digest: str, now: datetime
    ) -> TableSessionRecord | None: ...

    def issue_token(
        self, *, business_id: int, session_id: int, token_digest: str,
        key_version: str, issued_at: datetime
    ) -> TableSessionRecord | None: ...

    def get_for_tenant(
        self, *, business_id: int, session_id: int
    ) -> TableSessionRecord | None: ...

    def lock_unissued_active_for_tenant(
        self, *, business_id: int, table_id: int, credential_id: int,
        session_id: int, now: datetime
    ) -> TableSessionRecord | None: ...

    def revoke(
        self, *, business_id: int, session_id: int, revoked_at: datetime
    ) -> bool: ...

    def revoke_for_table(
        self, *, business_id: int, table_id: int, revoked_at: datetime
    ) -> int: ...


class HandoffRepository(Protocol):
    # A one-time opaque code may discover its bound tenant exactly once;
    # every operation after that resolution is tenant-scoped.
    def resolve_unconsumed_by_digest(
        self, *, code_digests: tuple[str, ...], now: datetime
    ) -> HandoffRecord | None: ...

    def create(
        self, *, business_id: int, session_id: int, code_digest: str,
        key_version: str, created_at: datetime, expires_at: datetime
    ) -> HandoffRecord | None: ...

    def get_unconsumed_by_digest(
        self, *, code_digests: tuple[str, ...], now: datetime
    ) -> HandoffRecord | None: ...

    def consume_locked(
        self, *, business_id: int, session_id: int, handoff_id: int,
        code_digests: tuple[str, ...], now: datetime
    ) -> HandoffRecord | None: ...


class UnitOfWork(Protocol):
    """Provides one atomic boundary for multi-repository state transitions."""

    def __enter__(self) -> UnitOfWork: ...

    def __exit__(self, exc_type: object, exc: object, traceback: object) -> bool | None: ...
