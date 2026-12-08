from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Callable, Protocol

from table_context.domain.ports import (
    QrCredentialRepository,
    TableRepository,
    TableSessionRepository,
    UnitOfWork,
)


class Clock(Protocol):
    def now(self) -> datetime: ...


class CredentialMaterial(Protocol):
    def issue_qr(self) -> tuple[str, str, str]:
        """Return (raw token, keyed digest, key version)."""


@dataclass(frozen=True)
class IssuedQrCredential:
    credential_id: int
    raw_token: str


class TableUnavailable(Exception):
    """The requested table or credential is unavailable."""


class IssueQrCredential:
    """Rotate a table's QR credential; reveal the raw token only once."""

    def __init__(
        self,
        *,
        tables: TableRepository,
        credentials: QrCredentialRepository,
        uow_factory: Callable[[], UnitOfWork],
        clock: Clock,
        material: CredentialMaterial,
    ) -> None:
        self.tables = tables
        self.credentials = credentials
        self.uow_factory = uow_factory
        self.clock = clock
        self.material = material

    def execute(
        self, *, business_id: int, table_id: int, actor_id: int | None
    ) -> IssuedQrCredential:
        now = self.clock.now()
        raw_token, digest, key_version = self.material.issue_qr()
        with self.uow_factory():
            table = self.tables.lock_for_tenant(
                business_id=business_id, table_id=table_id
            )
            if table is None or not table.is_active or not table.business_is_active:
                raise TableUnavailable("Table context is unavailable.")
            self.credentials.revoke_active_for_table(
                business_id=business_id, table_id=table_id, revoked_at=now
            )
            created = self.credentials.create(
                business_id=business_id,
                table_id=table_id,
                token_digest=digest,
                key_version=key_version,
                issued_at=now,
                actor_id=actor_id,
            )
            if created is None:
                raise TableUnavailable("Table context is unavailable.")
        return IssuedQrCredential(created.credential_id, raw_token)


class RevokeQrCredential:
    def __init__(
        self,
        *,
        credentials: QrCredentialRepository,
        uow_factory: Callable[[], UnitOfWork],
        clock: Clock,
    ) -> None:
        self.credentials = credentials
        self.uow_factory = uow_factory
        self.clock = clock

    def execute(self, *, business_id: int, credential_id: int) -> None:
        with self.uow_factory():
            if not self.credentials.revoke(
                business_id=business_id,
                credential_id=credential_id,
                revoked_at=self.clock.now(),
            ):
                raise TableUnavailable("Table context is unavailable.")


class DeactivateTable:
    def __init__(
        self,
        *,
        tables: TableRepository,
        credentials: QrCredentialRepository,
        sessions: TableSessionRepository,
        uow_factory: Callable[[], UnitOfWork],
        clock: Clock,
    ) -> None:
        self.tables = tables
        self.credentials = credentials
        self.sessions = sessions
        self.uow_factory = uow_factory
        self.clock = clock

    def execute(self, *, business_id: int, table_id: int) -> None:
        now = self.clock.now()
        with self.uow_factory():
            table = self.tables.lock_for_tenant(
                business_id=business_id, table_id=table_id
            )
            if table is None:
                raise TableUnavailable("Table context is unavailable.")
            self.tables.set_active(
                business_id=business_id, table_id=table_id, is_active=False
            )
            self.credentials.revoke_active_for_table(
                business_id=business_id, table_id=table_id, revoked_at=now
            )
            self.sessions.revoke_for_table(
                business_id=business_id, table_id=table_id, revoked_at=now
            )
