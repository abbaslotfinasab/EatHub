"""Public service facade for the table-context application use cases.

Administrative operations require an explicit business_id. QR and handoff
bootstrap operations may resolve tenant context only from opaque high-entropy
credentials; callers must never provide authority-bearing tenant data.
"""
from dataclasses import dataclass
import re

from table_context.application.use_cases import TableUnavailable
from table_context.infrastructure.runtime import (
    build_consume_handoff_code,
    build_deactivate_table,
    build_issue_qr_credential,
    build_resolve_qr_token,
    build_resolve_session_credential,
    build_revoke_qr_credential,
    build_revoke_table_session,
)


_TOKEN_RE = re.compile(r"^[A-Za-z0-9_-]{43}$")
_HANDOFF_RE = re.compile(r"^[A-Za-z0-9_-]{32}$")


class TableContextError(Exception):
    """Base error for table-context operations."""


class TableContextInvalid(TableContextError):
    """Credential or tenant-scoped resource is unavailable."""


class TableContextConfigurationError(TableContextError):
    """Required HMAC key configuration is missing or invalid."""


@dataclass(frozen=True)
class QrCredentialIssue:
    credential_id: int
    raw_token: str


@dataclass(frozen=True)
class TableResolution:
    business_id: int
    table_id: int
    table_session_id: int
    session_expires_at: object
    handoff_code: str
    handoff_expires_at: object


@dataclass(frozen=True)
class TrustedTableSession:
    business_id: int
    table_id: int
    table_session_id: int
    expires_at: object
    bearer_credential: str


def _translate_unavailable(operation):
    try:
        return operation()
    except TableUnavailable as exc:
        raise TableContextInvalid(str(exc)) from exc
    except RuntimeError as exc:
        # Runtime configuration must fail closed and must not leak key details.
        if "table-context" in str(exc).lower() or "key" in str(exc).lower() or "ttl" in str(exc).lower():
            raise TableContextConfigurationError("Table-context configuration is unavailable.") from exc
        raise


def issue_qr_credential(*, business_id, table_id, actor_id=None):
    """Issue/rotate a QR for a table inside the explicitly selected tenant."""
    issued = _translate_unavailable(lambda: build_issue_qr_credential().execute(
        business_id=business_id, table_id=table_id, actor_id=actor_id
    ))
    return QrCredentialIssue(credential_id=issued.credential_id, raw_token=issued.raw_token)


def resolve_qr_token(raw_token):
    """Resolve opaque QR material into a new session and one-time handoff."""
    if not isinstance(raw_token, str) or not _TOKEN_RE.fullmatch(raw_token):
        raise TableContextInvalid("Table context is unavailable.")
    resolved = _translate_unavailable(lambda: build_resolve_qr_token().execute(raw_token=raw_token))
    return TableResolution(
        business_id=resolved.business_id,
        table_id=resolved.table_id,
        table_session_id=resolved.table_session_id,
        session_expires_at=resolved.session_expires_at,
        handoff_code=resolved.handoff_code,
        handoff_expires_at=resolved.handoff_expires_at,
    )


def consume_handoff_code(raw_code):
    """Atomically exchange a one-time handoff for a session bearer."""
    if not isinstance(raw_code, str) or not _HANDOFF_RE.fullmatch(raw_code):
        raise TableContextInvalid("Handoff code is unavailable.")
    trusted = _translate_unavailable(lambda: build_consume_handoff_code().execute(raw_code=raw_code))
    return TrustedTableSession(
        business_id=trusted.business_id,
        table_id=trusted.table_id,
        table_session_id=trusted.table_session_id,
        expires_at=trusted.expires_at,
        bearer_credential=trusted.bearer_credential,
    )


def resolve_session_credential(raw_credential):
    """Resolve a bearer into server-derived context; never accept tenant claims."""
    if not isinstance(raw_credential, str) or not _TOKEN_RE.fullmatch(raw_credential):
        raise TableContextInvalid("Table session is unavailable.")
    session = _translate_unavailable(
        lambda: build_resolve_session_credential().execute(raw_credential=raw_credential)
    )
    return {
        "business_id": session.business_id,
        "table_id": session.table_id,
        "table_session_id": session.session_id,
        "expires_at": session.expires_at,
    }


def revoke_qr_credential(*, business_id, credential_id):
    """Revoke a QR only within the explicitly selected tenant."""
    return _translate_unavailable(lambda: build_revoke_qr_credential().execute(
        business_id=business_id, credential_id=credential_id
    ))


def revoke_table_session(*, business_id, table_session_id):
    """Revoke one session only within the explicitly selected tenant."""
    return _translate_unavailable(lambda: build_revoke_table_session().execute(
        business_id=business_id, session_id=table_session_id
    ))


def deactivate_table(*, business_id, table_id):
    """Deactivate a table and revoke its credentials/sessions within one tenant."""
    return _translate_unavailable(lambda: build_deactivate_table().execute(
        business_id=business_id, table_id=table_id
    ))
