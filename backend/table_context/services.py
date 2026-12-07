import hashlib
import hmac
import re
import secrets
from dataclasses import dataclass
from datetime import timedelta

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from table_context.models import Table, TableHandoffCode, TableQrCredential, TableSession


_TOKEN_RE = re.compile(r"^[A-Za-z0-9_-]{43}$")
_HANDOFF_RE = re.compile(r"^[A-Za-z0-9_-]{32}$")


class TableContextError(Exception):
    """Base error for table-context operations."""


class TableContextInvalid(TableContextError):
    """Credential is malformed, unknown, revoked, expired or inactive."""


class TableContextConfigurationError(TableContextError):
    """Required HMAC key configuration is missing or invalid."""


@dataclass(frozen=True)
class QrCredentialIssue:
    credential_id: int
    raw_token: str


@dataclass(frozen=True)
class TableResolution:
    business_id: int
    business_slug: str
    business_name: str
    table_id: int
    table_label: str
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


def _keyring():
    configured = getattr(settings, "TABLE_CONTEXT_HMAC_KEYS", None)
    if not isinstance(configured, dict) or not configured:
        raise TableContextConfigurationError("Table-context HMAC keyring is not configured.")

    result = {}
    for version, value in configured.items():
        if not isinstance(version, str) or not version or len(version) > 32:
            raise TableContextConfigurationError("Invalid table-context HMAC key version.")
        if isinstance(value, str):
            value = value.encode("utf-8")
        if not isinstance(value, bytes) or len(value) < 32:
            raise TableContextConfigurationError("Each table-context HMAC key must contain at least 32 bytes.")
        result[version] = value
    return result


def _active_key():
    keyring = _keyring()
    version = getattr(settings, "TABLE_CONTEXT_ACTIVE_HMAC_KEY_VERSION", None)
    if not isinstance(version, str) or version not in keyring:
        raise TableContextConfigurationError("Active table-context HMAC key version is unavailable.")
    return version, keyring[version]


def _digest(purpose, raw_value, key):
    message = f"eathub:table-context:{purpose}:v1:{raw_value}".encode("utf-8")
    return hmac.new(key, message, hashlib.sha256).hexdigest()


def _candidate_digests(purpose, raw_value):
    return {
        version: _digest(purpose, raw_value, key)
        for version, key in _keyring().items()
    }


def _random_token():
    # 32 bytes = 256 bits; token_urlsafe produces 43 URL-safe characters.
    return secrets.token_urlsafe(32)


def _random_handoff_code():
    # 24 bytes = 192 bits; token_urlsafe produces 32 URL-safe characters.
    return secrets.token_urlsafe(24)


def issue_qr_credential(*, table_id, actor_id=None):
    """Rotate the stable physical QR and reveal its raw token exactly once."""
    now = timezone.now()
    key_version, key = _active_key()
    raw_token = _random_token()
    digest = _digest("qr", raw_token, key)

    with transaction.atomic():
        table = Table.objects.select_for_update().select_related("business").get(pk=table_id)
        if not table.is_active or not table.business.is_active:
            raise TableContextInvalid("Table context is unavailable.")

        TableQrCredential.objects.filter(
            table=table,
            revoked_at__isnull=True,
        ).update(revoked_at=now, updated_at=now)

        credential = TableQrCredential.objects.create(
            table=table,
            token_digest=digest,
            key_version=key_version,
            issued_at=now,
            issued_by_id=actor_id,
        )

    return QrCredentialIssue(credential_id=credential.pk, raw_token=raw_token)


def resolve_qr_token(raw_token):
    """Resolve a physical QR and create an independent session plus one-time handoff."""
    if not isinstance(raw_token, str) or not _TOKEN_RE.fullmatch(raw_token):
        raise TableContextInvalid("Table context is unavailable.")

    candidates = _candidate_digests("qr", raw_token)
    now = timezone.now()
    key_version, key = _active_key()
    session_minutes = int(getattr(settings, "TABLE_CONTEXT_SESSION_TTL_MINUTES", 120))
    handoff_minutes = int(getattr(settings, "TABLE_CONTEXT_HANDOFF_TTL_MINUTES", 5))
    if not 1 <= session_minutes <= 1440 or not 1 <= handoff_minutes <= 15:
        raise TableContextConfigurationError("Table-context TTL configuration is outside safe bounds.")

    handoff_code = _random_handoff_code()
    handoff_digest = _digest("handoff", handoff_code, key)

    with transaction.atomic():
        credential = (
            TableQrCredential.objects.select_for_update(of=("self",))
            .select_related("table", "table__business")
            .filter(token_digest__in=list(candidates.values()), revoked_at__isnull=True)
            .first()
        )
        if (
            credential is None
            or not credential.table.is_active
            or not credential.table.business.is_active
        ):
            raise TableContextInvalid("Table context is unavailable.")

        session = TableSession.objects.create(
            qr_credential=credential,
            expires_at=now + timedelta(minutes=session_minutes),
        )
        handoff = TableHandoffCode.objects.create(
            table_session=session,
            code_digest=handoff_digest,
            key_version=key_version,
            expires_at=now + timedelta(minutes=handoff_minutes),
        )

    return TableResolution(
        business_id=credential.table.business_id,
        business_slug=credential.table.business.slug,
        business_name=credential.table.business.name,
        table_id=credential.table_id,
        table_label=credential.table.label,
        table_session_id=session.pk,
        session_expires_at=session.expires_at,
        handoff_code=handoff_code,
        handoff_expires_at=handoff.expires_at,
    )


def consume_handoff_code(raw_code):
    """Atomically exchange a one-time handoff for a server-held session credential."""
    if not isinstance(raw_code, str) or not _HANDOFF_RE.fullmatch(raw_code):
        raise TableContextInvalid("Handoff code is unavailable.")

    candidates = _candidate_digests("handoff", raw_code)
    now = timezone.now()
    key_version, key = _active_key()
    bearer = _random_token()
    bearer_digest = _digest("session", bearer, key)

    with transaction.atomic():
        # Lock only the handoff row here. Locking joined table/credential rows in
        # this query would invert the table -> credential -> session lock order
        # used by rotation and deactivation, creating a PostgreSQL deadlock risk.
        handoff = (
            TableHandoffCode.objects.select_for_update(of=("self",))
            .filter(code_digest__in=list(candidates.values()))
            .first()
        )
        if handoff is None or handoff.consumed_at is not None or handoff.expires_at <= now:
            raise TableContextInvalid("Handoff code is unavailable.")

        session = (
            TableSession.objects.select_related(
                "qr_credential",
                "qr_credential__table",
                "qr_credential__table__business",
            )
            .get(pk=handoff.table_session_id)
        )
        if (
            session.revoked_at is not None
            or session.expires_at <= now
            or session.session_token_digest is not None
            or session.qr_credential.revoked_at is not None
            or not session.table.is_active
            or not session.table.business.is_active
        ):
            raise TableContextInvalid("Handoff code is unavailable.")

        handoff.consumed_at = now
        handoff.save(update_fields=("consumed_at", "updated_at"))
        session.session_token_digest = bearer_digest
        session.session_key_version = key_version
        session.token_issued_at = now
        session.save(update_fields=(
            "session_token_digest",
            "session_key_version",
            "token_issued_at",
            "updated_at",
        ))

    return TrustedTableSession(
        business_id=session.table.business_id,
        table_id=session.qr_credential.table_id,
        table_session_id=session.pk,
        expires_at=session.expires_at,
        bearer_credential=bearer,
    )


def resolve_session_credential(raw_credential):
    """Validate a trusted adapter's bearer credential and return server-derived context."""
    if not isinstance(raw_credential, str) or not _TOKEN_RE.fullmatch(raw_credential):
        raise TableContextInvalid("Table session is unavailable.")

    candidates = _candidate_digests("session", raw_credential)
    now = timezone.now()
    with transaction.atomic():
        session = (
            TableSession.objects.select_related(
                "qr_credential",
                "qr_credential__table",
                "qr_credential__table__business",
            )
            .filter(
                session_token_digest__in=list(candidates.values()),
                revoked_at__isnull=True,
                expires_at__gt=now,
                qr_credential__revoked_at__isnull=True,
                qr_credential__table__is_active=True,
                qr_credential__table__business__is_active=True,
            )
            .first()
        )
        if session is None:
            raise TableContextInvalid("Table session is unavailable.")

    return {
        "business_id": session.table.business_id,
        "table_id": session.qr_credential.table_id,
        "table_session_id": session.pk,
        "expires_at": session.expires_at,
    }


def revoke_qr_credential(*, credential_id):
    """Revoke a physical QR credential; existing sessions fail on their next use."""
    now = timezone.now()
    with transaction.atomic():
        table_id = TableQrCredential.objects.filter(pk=credential_id).values_list("table_id", flat=True).first()
        if table_id is None:
            raise TableContextInvalid("Table context is unavailable.")
        Table.objects.select_for_update().get(pk=table_id)
        credential = TableQrCredential.objects.select_for_update().filter(
            pk=credential_id,
            table_id=table_id,
        ).first()
        if credential is None:
            raise TableContextInvalid("Table context is unavailable.")
        if credential.revoked_at is None:
            credential.revoked_at = now
            credential.save(update_fields=("revoked_at", "updated_at"))


def revoke_table_session(*, table_session_id):
    """Revoke one per-scan session without affecting other guests at the same table."""
    now = timezone.now()
    with transaction.atomic():
        session = TableSession.objects.select_for_update().filter(pk=table_session_id).first()
        if session is None:
            raise TableContextInvalid("Table session is unavailable.")
        if session.revoked_at is None:
            session.revoked_at = now
            session.save(update_fields=("revoked_at", "updated_at"))


def deactivate_table(*, table_id):
    """Deactivate a physical table and invalidate all of its QR credentials and sessions."""
    now = timezone.now()
    with transaction.atomic():
        table = Table.objects.select_for_update().filter(pk=table_id).first()
        if table is None:
            raise TableContextInvalid("Table context is unavailable.")
        if table.is_active:
            table.is_active = False
            table.save(update_fields=("is_active", "updated_at"))
        TableQrCredential.objects.filter(
            table=table,
            revoked_at__isnull=True,
        ).update(revoked_at=now, updated_at=now)
        TableSession.objects.filter(
            qr_credential__table=table,
            revoked_at__isnull=True,
        ).update(revoked_at=now, updated_at=now)
