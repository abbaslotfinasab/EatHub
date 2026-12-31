"""Production composition for table-context application use cases.

This module is the single Django-specific composition boundary. Domain and
application modules remain framework-independent; callers receive use cases,
not ORM repositories or credential primitives.
"""
from __future__ import annotations

import hashlib
import hmac
import secrets
from datetime import timedelta

from django.conf import settings
from django.utils import timezone

from table_context.application.use_cases import (
    Clock,
    ConsumeHandoffCode,
    DeactivateTable,
    IssueQrCredential,
    ResolveQrToken,
    ResolveSessionCredential,
    RevokeQrCredential,
    SecretMaterial,
)
from table_context.application.session_revocation import RevokeTableSession
from table_context.infrastructure.session_revocation import (
    DjangoQrCredentialRevocationLockRepository,
    DjangoTableSessionRevocationRepository,
)
from table_context.infrastructure.repositories import (
    DjangoHandoffRepository,
    DjangoQrCredentialRepository,
    DjangoTableRepository,
    DjangoTableSessionRepository,
    DjangoUnitOfWork,
)


class DjangoClock(Clock):
    def now(self):
        return timezone.now()


class DjangoCredentialMaterial:
    """Generate QR credentials and persist only versioned keyed digests."""

    def issue_qr(self) -> tuple[str, str, str]:
        raw = secrets.token_urlsafe(32)
        version, key = _active_key()
        return raw, _digest("qr", raw, key), version


class DjangoSecretMaterial(SecretMaterial):
    """Generate high-entropy handoff/session secrets and keyring candidates."""

    def issue(self, purpose: str) -> tuple[str, str, str]:
        if purpose not in {"handoff", "session", "oauth_code"}:
            raise ValueError("Unsupported table-context secret purpose.")
        raw = secrets.token_urlsafe(24 if purpose == "handoff" else 32)
        version, key = _active_key()
        return raw, _digest(purpose, raw, key), version

    def candidates(self, purpose: str, raw_value: str) -> tuple[str, ...]:
        if purpose not in {"qr", "handoff", "session", "oauth_code"}:
            raise ValueError("Unsupported table-context secret purpose.")
        if not isinstance(raw_value, str) or not raw_value:
            return ()
        return tuple(
            _digest(purpose, raw_value, key)
            for _version, key in _keyring().items()
        )


def _keyring() -> dict[str, bytes]:
    configured = getattr(settings, "TABLE_CONTEXT_HMAC_KEYS", None)
    if not isinstance(configured, dict) or not configured:
        raise RuntimeError("Table-context HMAC keyring is not configured.")
    keys: dict[str, bytes] = {}
    for version, value in configured.items():
        if not isinstance(version, str) or not version or len(version) > 32:
            raise RuntimeError("Invalid table-context HMAC key version.")
        key = value.encode("utf-8") if isinstance(value, str) else value
        if not isinstance(key, bytes) or len(key) < 32:
            raise RuntimeError("Each table-context HMAC key must contain at least 32 bytes.")
        keys[version] = key
    return keys


def _active_key() -> tuple[str, bytes]:
    keys = _keyring()
    version = getattr(settings, "TABLE_CONTEXT_ACTIVE_HMAC_KEY_VERSION", None)
    if not isinstance(version, str) or version not in keys:
        raise RuntimeError("Active table-context HMAC key version is unavailable.")
    return version, keys[version]


def _digest(purpose: str, raw_value: str, key: bytes) -> str:
    # These inputs are cryptographically random bearer tokens (secrets.token_urlsafe),
    # not user-chosen passwords. A keyed HMAC-SHA256 digest prevents offline token
    # verification after a database-only compromise while retaining deterministic
    # lookup and key rotation. Password KDFs are not appropriate for these tokens.
    message = f"eathub:table-context:{purpose}:v1:{raw_value}".encode("utf-8")
    # codeql[py/weak-sensitive-data-hashing] HMAC-SHA256 over high-entropy random tokens is intentional.
    return hmac.new(key, message, hashlib.sha256).hexdigest()


def _ttls() -> tuple[timedelta, timedelta]:
    session_minutes = int(getattr(settings, "TABLE_CONTEXT_SESSION_TTL_MINUTES", 120))
    handoff_minutes = int(getattr(settings, "TABLE_CONTEXT_HANDOFF_TTL_MINUTES", 5))
    if not 1 <= session_minutes <= 1440 or not 1 <= handoff_minutes <= 15:
        raise RuntimeError("Table-context TTL configuration is outside safe bounds.")
    return timedelta(minutes=session_minutes), timedelta(minutes=handoff_minutes)


def build_issue_qr_credential() -> IssueQrCredential:
    return IssueQrCredential(
        tables=DjangoTableRepository(),
        credentials=DjangoQrCredentialRepository(),
        uow_factory=DjangoUnitOfWork,
        clock=DjangoClock(),
        material=DjangoCredentialMaterial(),
    )


def build_revoke_qr_credential() -> RevokeQrCredential:
    return RevokeQrCredential(
        tables=DjangoTableRepository(),
        credentials=DjangoQrCredentialRepository(),
        uow_factory=DjangoUnitOfWork,
        clock=DjangoClock(),
    )


def build_deactivate_table() -> DeactivateTable:
    return DeactivateTable(
        tables=DjangoTableRepository(),
        credentials=DjangoQrCredentialRepository(),
        sessions=DjangoTableSessionRepository(),
        uow_factory=DjangoUnitOfWork,
        clock=DjangoClock(),
    )


def build_resolve_qr_token() -> ResolveQrToken:
    session_ttl, handoff_ttl = _ttls()
    return ResolveQrToken(
        tables=DjangoTableRepository(),
        credentials=DjangoQrCredentialRepository(),
        sessions=DjangoTableSessionRepository(),
        handoffs=DjangoHandoffRepository(),
        uow_factory=DjangoUnitOfWork,
        clock=DjangoClock(),
        material=DjangoSecretMaterial(),
        session_ttl=session_ttl,
        handoff_ttl=handoff_ttl,
    )


def build_consume_handoff_code() -> ConsumeHandoffCode:
    return ConsumeHandoffCode(
        tables=DjangoTableRepository(),
        credentials=DjangoQrCredentialRepository(),
        handoffs=DjangoHandoffRepository(),
        sessions=DjangoTableSessionRepository(),
        uow_factory=DjangoUnitOfWork,
        clock=DjangoClock(),
        material=DjangoSecretMaterial(),
    )


def build_resolve_session_credential() -> ResolveSessionCredential:
    return ResolveSessionCredential(
        sessions=DjangoTableSessionRepository(),
        clock=DjangoClock(),
        material=DjangoSecretMaterial(),
    )


def build_revoke_table_session() -> RevokeTableSession:
    return RevokeTableSession(
        tables=DjangoTableRepository(),
        credentials=DjangoQrCredentialRevocationLockRepository(),
        sessions=DjangoTableSessionRevocationRepository(),
        uow_factory=DjangoUnitOfWork,
        clock=DjangoClock(),
    )
