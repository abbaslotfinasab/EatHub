"""Resolve an active TableSession from a cryptographically verified token claim.

This application use case accepts a session ID only after the OAuth adapter has
validated the signed guest-binding claim. The ID is a locator, not a secret.
"""
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol

from table_context.application.use_cases import Clock, TableUnavailable


@dataclass(frozen=True, slots=True)
class ActiveTableSession:
    business_id: int
    table_id: int
    table_session_id: int
    expires_at: datetime


class ActiveTableSessionReader(Protocol):
    def resolve_active_by_id(
        self, *, session_id: int, now: datetime
    ) -> ActiveTableSession | None: ...


class ResolveActiveTableSession:
    """Resolve the signed session reference against current persisted state."""

    def __init__(self, *, sessions: ActiveTableSessionReader, clock: Clock) -> None:
        self._sessions = sessions
        self._clock = clock

    def execute(self, *, session_id: int) -> ActiveTableSession:
        if isinstance(session_id, bool) or not isinstance(session_id, int) or session_id <= 0:
            raise TableUnavailable("Table session is unavailable.")
        session = self._sessions.resolve_active_by_id(
            session_id=session_id,
            now=self._clock.now(),
        )
        if session is None:
            raise TableUnavailable("Table session is unavailable.")
        return session
