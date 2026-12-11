from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Callable, Protocol

from table_context.domain.ports import (
    HandoffRepository,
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


class SecretMaterial(Protocol):
    def issue(self, purpose: str) -> tuple[str, str, str]: ...

    def candidates(self, purpose: str, raw_value: str) -> tuple[str, ...]: ...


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
    """Revoke a QR only after serializing on its Business and Table parents."""

    def __init__(
        self,
        *,
        tables: TableRepository,
        credentials: QrCredentialRepository,
        uow_factory: Callable[[], UnitOfWork],
        clock: Clock,
    ) -> None:
        self.tables = tables
        self.credentials = credentials
        self.uow_factory = uow_factory
        self.clock = clock

    def execute(self, *, business_id: int, credential_id: int) -> None:
        with self.uow_factory():
            # This first read is a locator only. The parent chain is locked
            # below, then the credential is re-read under its own row lock.
            locator = self.credentials.get_for_tenant(
                business_id=business_id, credential_id=credential_id
            )
            if locator is None:
                raise TableUnavailable("Table context is unavailable.")
            table = self.tables.lock_for_tenant(
                business_id=business_id, table_id=locator.table_id
            )
            if table is None or not self.credentials.revoke(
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



@dataclass(frozen=True)
class ResolvedTableContext:
    business_id: int
    table_id: int
    table_session_id: int
    session_expires_at: datetime
    handoff_code: str
    handoff_expires_at: datetime


@dataclass(frozen=True)
class TrustedSession:
    business_id: int
    table_id: int
    table_session_id: int
    expires_at: datetime
    bearer_credential: str


class ResolveQrToken:
    """Resolve QR digest, lock its tenant/table/credential chain, then bootstrap."""

    def __init__(self, *, tables: TableRepository, credentials: QrCredentialRepository,
                 sessions: TableSessionRepository, handoffs: HandoffRepository,
                 uow_factory: Callable[[], UnitOfWork], clock: Clock,
                 material: SecretMaterial, session_ttl: timedelta,
                 handoff_ttl: timedelta) -> None:
        self.tables, self.credentials = tables, credentials
        self.sessions, self.handoffs = sessions, handoffs
        self.uow_factory, self.clock, self.material = uow_factory, clock, material
        self.session_ttl, self.handoff_ttl = session_ttl, handoff_ttl

    def execute(self, *, raw_token: str) -> ResolvedTableContext:
        if not isinstance(raw_token, str) or not raw_token:
            raise TableUnavailable("Table context is unavailable.")
        candidates = self.material.candidates("qr", raw_token)
        now = self.clock.now()
        code, code_digest, key_version = self.material.issue("handoff")
        with self.uow_factory():
            locator = None
            matched_digest = None
            for digest in candidates:
                locator = self.credentials.resolve_active_by_digest(token_digest=digest)
                if locator is not None:
                    matched_digest = digest
                    break
            if locator is None or matched_digest is None:
                raise TableUnavailable("Table context is unavailable.")

            # The digest lookup is locator-only. Every bootstrap must serialize
            # against tenant/table lifecycle writers before the QR is trusted.
            table = self.tables.lock_for_tenant(
                business_id=locator.business_id, table_id=locator.table_id
            )
            if table is None:
                raise TableUnavailable("Table context is unavailable.")
            credential = self.credentials.lock_active_for_tenant(
                business_id=locator.business_id,
                table_id=locator.table_id,
                credential_id=locator.credential_id,
                token_digest=matched_digest,
            )
            if credential is None:
                raise TableUnavailable("Table context is unavailable.")

            # Business → Table → QR locks remain held through both inserts.
            session = self.sessions.create(
                business_id=credential.business_id,
                credential_id=credential.credential_id,
                expires_at=now + self.session_ttl,
            )
            if session is None:
                raise TableUnavailable("Table context is unavailable.")
            handoff = self.handoffs.create(
                business_id=credential.business_id,
                session_id=session.session_id,
                code_digest=code_digest,
                key_version=key_version,
                created_at=now,
                expires_at=min(session.expires_at, now + self.handoff_ttl),
            )
            if handoff is None:
                raise TableUnavailable("Table context is unavailable.")
        return ResolvedTableContext(
            credential.business_id, credential.table_id, session.session_id,
            session.expires_at, code, handoff.expires_at,
        )


class ConsumeHandoffCode:
    """Consume handoff under Business → Table → QR → Session → Handoff locks."""

    def __init__(self, *, tables: TableRepository, credentials: QrCredentialRepository,
                 handoffs: HandoffRepository, sessions: TableSessionRepository,
                 uow_factory: Callable[[], UnitOfWork], clock: Clock,
                 material: SecretMaterial) -> None:
        self.tables, self.credentials = tables, credentials
        self.handoffs, self.sessions = handoffs, sessions
        self.uow_factory, self.clock, self.material = uow_factory, clock, material

    def execute(self, *, raw_code: str) -> TrustedSession:
        if not isinstance(raw_code, str) or not raw_code:
            raise TableUnavailable("Handoff code is unavailable.")
        candidates = self.material.candidates("handoff", raw_code)
        now = self.clock.now()
        bearer, digest, key_version = self.material.issue("session")
        with self.uow_factory():
            # The digest lookup is a locator only; all parents are locked and
            # revalidated before the one-time handoff row is consumed.
            locator = self.handoffs.get_unconsumed_by_digest(
                code_digests=candidates, now=now
            )
            if locator is None:
                raise TableUnavailable("Handoff code is unavailable.")
            session_locator = self.sessions.get_for_tenant(
                business_id=locator.business_id, session_id=locator.session_id
            )
            if session_locator is None:
                raise TableUnavailable("Handoff code is unavailable.")
            table = self.tables.lock_for_tenant(
                business_id=locator.business_id, table_id=session_locator.table_id
            )
            if table is None:
                raise TableUnavailable("Handoff code is unavailable.")
            credential_locator = self.credentials.get_for_tenant(
                business_id=locator.business_id,
                credential_id=session_locator.credential_id,
            )
            if credential_locator is None:
                raise TableUnavailable("Handoff code is unavailable.")
            credential = self.credentials.lock_active_for_tenant(
                business_id=locator.business_id,
                table_id=session_locator.table_id,
                credential_id=credential_locator.credential_id,
                token_digest=credential_locator.token_digest,
            )
            if credential is None:
                raise TableUnavailable("Handoff code is unavailable.")
            session = self.sessions.lock_unissued_active_for_tenant(
                business_id=locator.business_id,
                table_id=session_locator.table_id,
                credential_id=credential.credential_id,
                session_id=locator.session_id,
                now=now,
            )
            if session is None:
                raise TableUnavailable("Handoff code is unavailable.")
            handoff = self.handoffs.consume_locked(
                business_id=locator.business_id,
                session_id=locator.session_id,
                handoff_id=locator.handoff_id,
                code_digests=candidates,
                now=now,
            )
            if handoff is None:
                raise TableUnavailable("Handoff code is unavailable.")
            issued = self.sessions.issue_token(
                business_id=locator.business_id,
                session_id=session.session_id,
                token_digest=digest,
                key_version=key_version,
                issued_at=now,
            )
            if issued is None:
                raise TableUnavailable("Handoff code is unavailable.")
        return TrustedSession(
            issued.business_id, issued.table_id, issued.session_id,
            issued.expires_at, bearer,
        )


class ResolveSessionCredential:
    """Resolve a bearer digest into trusted, server-derived table context."""

    def __init__(self, *, sessions: TableSessionRepository,
                 clock: Clock, material: SecretMaterial) -> None:
        self.sessions, self.clock, self.material = sessions, clock, material

    def execute(self, *, raw_credential: str):
        if not isinstance(raw_credential, str) or not raw_credential:
            raise TableUnavailable("Table session is unavailable.")
        now = self.clock.now()
        for digest in self.material.candidates("session", raw_credential):
            session = self.sessions.get_active_by_digest(
                business_id=None, token_digest=digest, now=now
            )
            if session is not None:
                return session
        raise TableUnavailable("Table session is unavailable.")



class RevokeTableSession:
    """Revoke one session without affecting other scans at the same table."""

    def __init__(self, *, sessions: TableSessionRepository,
                 uow_factory: Callable[[], UnitOfWork], clock: Clock) -> None:
        self.sessions, self.uow_factory, self.clock = sessions, uow_factory, clock

    def execute(self, *, business_id: int, session_id: int) -> None:
        with self.uow_factory():
            if not self.sessions.revoke(
                business_id=business_id,
                session_id=session_id,
                revoked_at=self.clock.now(),
            ):
                raise TableUnavailable("Table session is unavailable.")
