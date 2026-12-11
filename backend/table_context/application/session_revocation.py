"""Serialized TableSession revocation using the canonical parent lock order."""
from __future__ import annotations

from datetime import datetime
from typing import Callable, Protocol

from table_context.domain.ports import UnitOfWork
from table_context.application.use_cases import TableUnavailable


class Clock(Protocol):
    def now(self) -> datetime: ...


class TableSessionUnavailable(TableUnavailable):
    """The requested session or one of its parents is unavailable."""


class RevokeTableSession:
    """Revoke exactly one session after Business → Table → QR → Session locks."""

    def __init__(self, *, tables, credentials, sessions,
                 uow_factory: Callable[[], UnitOfWork], clock: Clock) -> None:
        self.tables = tables
        self.credentials = credentials
        self.sessions = sessions
        self.uow_factory = uow_factory
        self.clock = clock

    def execute(self, *, business_id: int, session_id: int) -> None:
        with self.uow_factory():
            # Locator values are hints only; every parent is locked and
            # revalidated in canonical order before the target session.
            locator = self.sessions.get_for_tenant(
                business_id=business_id, session_id=session_id
            )
            if locator is None:
                raise TableSessionUnavailable("Table session is unavailable.")

            table = self.tables.lock_for_tenant(
                business_id=business_id, table_id=locator.table_id
            )
            if table is None:
                raise TableSessionUnavailable("Table session is unavailable.")

            credential = self.credentials.lock_for_tenant(
                business_id=business_id,
                table_id=locator.table_id,
                credential_id=locator.credential_id,
            )
            if credential is None or credential.table_id != locator.table_id:
                raise TableSessionUnavailable("Table session is unavailable.")

            if not self.sessions.revoke_locked(
                business_id=business_id,
                session_id=session_id,
                credential_id=credential.credential_id,
                revoked_at=self.clock.now(),
            ):
                raise TableSessionUnavailable("Table session is unavailable.")
