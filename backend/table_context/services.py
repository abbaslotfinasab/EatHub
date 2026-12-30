"""Public service facade for the table-context application use cases.

Administrative operations require an explicit business_id. QR and handoff
bootstrap operations resolve tenant context only from opaque high-entropy
credentials; callers must never provide authority-bearing tenant data.
"""
from dataclasses import dataclass
from datetime import timedelta
import base64
import hashlib
import hmac
import re
import secrets
import unicodedata
from urllib.parse import urlsplit

from django.db import transaction
from django.utils import timezone

from accounts.models import Business
from table_context.application.use_cases import TableUnavailable
from table_context.infrastructure.runtime import (
    DjangoSecretMaterial,
    build_consume_handoff_code,
    build_deactivate_table,
    build_issue_qr_credential,
    build_resolve_qr_token,
    build_resolve_session_credential,
    build_revoke_qr_credential,
    build_revoke_table_session,
)
from table_context.infrastructure.session_lookup_runtime import build_resolve_active_table_session
from table_context.models import (
    GuestOAuthAuthorizationCode,
    GuestOAuthAuthorizationTransaction,
    Table,
    TableHandoffCode,
    TableQrCredential,
    TableSession,
)


_TOKEN_RE = re.compile(r"^[A-Za-z0-9_-]{43}$")
_HANDOFF_RE = re.compile(r"^[A-Za-z0-9_-]{32}$")
_SESSION_ID_RE = re.compile(r"^[1-9][0-9]{0,19}$")
_PKCE_CHALLENGE_RE = re.compile(r"^[A-Za-z0-9_-]{43}$")
_PKCE_VERIFIER_RE = re.compile(r"^[A-Za-z0-9._~-]{43,128}$")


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


@dataclass(frozen=True)
class OAuthGuestSessionBinding:
    """Minimal server-derived claims input; never includes internal bearer data."""

    table_session_id: int
    expires_at: object


def _translate_unavailable(operation):
    try:
        return operation()
    except TableUnavailable as exc:
        raise TableContextInvalid(str(exc)) from exc
    except RuntimeError as exc:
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
        business_id=resolved.business_id, table_id=resolved.table_id,
        table_session_id=resolved.table_session_id, session_expires_at=resolved.session_expires_at,
        handoff_code=resolved.handoff_code, handoff_expires_at=resolved.handoff_expires_at,
    )


def consume_handoff_code(raw_code):
    """Legacy internal exchange for a table-session bearer; not a guest OAuth grant."""
    if not isinstance(raw_code, str) or not _HANDOFF_RE.fullmatch(raw_code):
        raise TableContextInvalid("Handoff code is unavailable.")
    trusted = _translate_unavailable(lambda: build_consume_handoff_code().execute(raw_code=raw_code))
    return TrustedTableSession(
        business_id=trusted.business_id, table_id=trusted.table_id,
        table_session_id=trusted.table_session_id, expires_at=trusted.expires_at,
        bearer_credential=trusted.bearer_credential,
    )


def _validate_guest_oauth_inputs(raw_code, client_id, redirect_uri, code_challenge):
    if not isinstance(raw_code, str) or not _HANDOFF_RE.fullmatch(raw_code):
        raise TableContextInvalid("Guest authorization is unavailable.")
    if not isinstance(client_id, str) or not client_id or client_id != client_id.strip() or len(client_id) > 128:
        raise TableContextInvalid("Guest authorization is unavailable.")
    if not isinstance(redirect_uri, str) or redirect_uri != redirect_uri.strip() or len(redirect_uri) > 2048:
        raise TableContextInvalid("Guest authorization is unavailable.")
    try:
        parsed = urlsplit(redirect_uri)
        parsed.port
    except ValueError as exc:
        raise TableContextInvalid("Guest authorization is unavailable.") from exc
    if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password or parsed.fragment:
        raise TableContextInvalid("Guest authorization is unavailable.")
    if not isinstance(code_challenge, str) or not _PKCE_CHALLENGE_RE.fullmatch(code_challenge):
        raise TableContextInvalid("Guest authorization is unavailable.")


def _locked_handoff(raw_code):
    """Lock and revalidate the full Business → Table → QR → Session → Handoff chain."""
    now = timezone.now()
    candidates = DjangoSecretMaterial().candidates("handoff", raw_code)
    locator = TableHandoffCode.objects.filter(
        code_digest__in=candidates, consumed_at__isnull=True, expires_at__gt=now,
    ).values(
        "pk", "table_session_id", "table_session__qr_credential__table_id",
        "table_session__qr_credential__table__business_id",
    ).first()
    if locator is None:
        raise TableContextInvalid("Guest authorization is unavailable.")

    business_id = locator["table_session__qr_credential__table__business_id"]
    table_id = locator["table_session__qr_credential__table_id"]
    session_id = locator["table_session_id"]
    business = Business.objects.select_for_update(of=("self",)).filter(pk=business_id, is_active=True).first()
    if business is None:
        raise TableContextInvalid("Guest authorization is unavailable.")
    table = Table.objects.select_for_update(of=("self",)).filter(
        pk=table_id, business_id=business_id, is_active=True,
    ).first()
    if table is None:
        raise TableContextInvalid("Guest authorization is unavailable.")
    credential = TableQrCredential.objects.select_for_update(of=("self",)).filter(
        table_id=table_id, table__business_id=business_id, revoked_at__isnull=True,
    ).first()
    if credential is None:
        raise TableContextInvalid("Guest authorization is unavailable.")
    session = TableSession.objects.select_for_update(of=("self",)).filter(
        pk=session_id, qr_credential_id=credential.pk, expires_at__gt=now,
        revoked_at__isnull=True, session_token_digest__isnull=True,
    ).first()
    if session is None:
        raise TableContextInvalid("Guest authorization is unavailable.")
    handoff = TableHandoffCode.objects.select_for_update(of=("self",)).filter(
        pk=locator["pk"], table_session_id=session_id, code_digest__in=candidates,
        consumed_at__isnull=True, expires_at__gt=now,
    ).first()
    if handoff is None:
        raise TableContextInvalid("Guest authorization is unavailable.")
    return handoff, session, now


def bind_handoff_for_guest_oauth(raw_code, *, client_id, redirect_uri, code_challenge):
    """Bind one fresh QR handoff to an exact registered-client PKCE transaction.

    The caller must validate the client registration and exact redirect URI
    against trusted server-side client metadata before invoking this function.
    PKCE method is fixed to S256; plain is never accepted.
    """
    _validate_guest_oauth_inputs(raw_code, client_id, redirect_uri, code_challenge)
    try:
        with transaction.atomic():
            handoff, _session, now = _locked_handoff(raw_code)
            if handoff.oauth_bound_at is not None:
                raise TableContextInvalid("Guest authorization is unavailable.")
            handoff.oauth_client_id = client_id
            handoff.oauth_redirect_uri = redirect_uri
            handoff.oauth_code_challenge = code_challenge
            handoff.oauth_bound_at = now
            handoff.save(update_fields=(
                "oauth_client_id", "oauth_redirect_uri", "oauth_code_challenge",
                "oauth_bound_at", "updated_at",
            ))
    except TableContextInvalid:
        raise
    except Exception as exc:
        raise TableContextInvalid("Guest authorization is unavailable.") from exc
    return True


def consume_handoff_for_guest_oauth(raw_code, *, client_id, redirect_uri, code_verifier):
    """Verify client, redirect and S256 verifier, then consume the handoff atomically."""
    if (
        not isinstance(raw_code, str) or not _HANDOFF_RE.fullmatch(raw_code)
        or not isinstance(client_id, str) or not client_id
        or not isinstance(redirect_uri, str) or not redirect_uri
        or not isinstance(code_verifier, str) or not _PKCE_VERIFIER_RE.fullmatch(code_verifier)
    ):
        raise TableContextInvalid("Guest authorization is unavailable.")
    digest = base64.urlsafe_b64encode(hashlib.sha256(code_verifier.encode("ascii")).digest()).rstrip(b"=").decode("ascii")
    try:
        with transaction.atomic():
            handoff, _session, _now = _locked_handoff(raw_code)
            if (
                handoff.oauth_bound_at is None
                or handoff.oauth_client_id != client_id
                or handoff.oauth_redirect_uri != redirect_uri
                or not isinstance(handoff.oauth_code_challenge, str)
                or not hmac.compare_digest(handoff.oauth_code_challenge, digest)
            ):
                raise TableContextInvalid("Guest authorization is unavailable.")
            trusted = consume_handoff_code(raw_code)
            return OAuthGuestSessionBinding(
                table_session_id=trusted.table_session_id,
                expires_at=trusted.expires_at,
            )
    except TableContextInvalid:
        raise
    except Exception as exc:
        raise TableContextInvalid("Guest authorization is unavailable.") from exc


def consume_handoff_for_oauth(raw_code, *, client_id, redirect_uri, code_verifier):
    """Provider adapter entry point; PKCE is mandatory for every guest issuance."""
    return consume_handoff_for_guest_oauth(
        raw_code, client_id=client_id, redirect_uri=redirect_uri, code_verifier=code_verifier,
    )


def resolve_session_credential(raw_credential):
    """Resolve a bearer into server-derived context; never accept tenant claims."""
    if not isinstance(raw_credential, str) or not _TOKEN_RE.fullmatch(raw_credential):
        raise TableContextInvalid("Table session is unavailable.")
    session = _translate_unavailable(
        lambda: build_resolve_session_credential().execute(raw_credential=raw_credential)
    )
    return {
        "business_id": session.business_id, "table_id": session.table_id,
        "table_session_id": session.session_id, "expires_at": session.expires_at,
    }


def resolve_table_session_id(table_session_id):
    """Resolve an ID only after its signed OAuth guest-binding claim is verified."""
    if isinstance(table_session_id, bool):
        raise TableContextInvalid("Table session is unavailable.")
    if isinstance(table_session_id, int):
        session_id = table_session_id
        if session_id <= 0:
            raise TableContextInvalid("Table session is unavailable.")
    elif isinstance(table_session_id, str) and _SESSION_ID_RE.fullmatch(table_session_id):
        session_id = int(table_session_id)
    else:
        raise TableContextInvalid("Table session is unavailable.")
    session = _translate_unavailable(
        lambda: build_resolve_active_table_session().execute(session_id=session_id)
    )
    return {
        "business_id": session.business_id, "table_id": session.table_id,
        "table_session_id": session.table_session_id, "expires_at": session.expires_at,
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



def _locked_handoff_by_id(handoff_id):
    """Lock a handoff's live authority chain without ever needing its raw secret."""
    now = timezone.now()
    locator = TableHandoffCode.objects.filter(
        pk=handoff_id, consumed_at__isnull=True, expires_at__gt=now,
    ).values(
        "pk", "table_session_id", "table_session__qr_credential__table_id",
        "table_session__qr_credential__table__business_id",
    ).first()
    if locator is None:
        raise TableContextInvalid("Guest authorization is unavailable.")

    business_id = locator["table_session__qr_credential__table__business_id"]
    table_id = locator["table_session__qr_credential__table_id"]
    session_id = locator["table_session_id"]
    business = Business.objects.select_for_update(of=("self",)).filter(
        pk=business_id, is_active=True,
    ).first()
    if business is None:
        raise TableContextInvalid("Guest authorization is unavailable.")
    table = Table.objects.select_for_update(of=("self",)).filter(
        pk=table_id, business_id=business_id, is_active=True,
    ).first()
    if table is None:
        raise TableContextInvalid("Guest authorization is unavailable.")
    credential = TableQrCredential.objects.select_for_update(of=("self",)).filter(
        table_id=table_id, table__business_id=business_id, revoked_at__isnull=True,
    ).first()
    if credential is None:
        raise TableContextInvalid("Guest authorization is unavailable.")
    session = TableSession.objects.select_for_update(of=("self",)).filter(
        pk=session_id, qr_credential_id=credential.pk, expires_at__gt=now,
        revoked_at__isnull=True, session_token_digest__isnull=True,
    ).first()
    if session is None:
        raise TableContextInvalid("Guest authorization is unavailable.")
    handoff = TableHandoffCode.objects.select_for_update(of=("self",)).filter(
        pk=locator["pk"], table_session_id=session_id,
        consumed_at__isnull=True, expires_at__gt=now,
    ).first()
    if handoff is None:
        raise TableContextInvalid("Guest authorization is unavailable.")
    return handoff, session, now




def issue_guest_oauth_authorization_code(
    transaction_id, raw_handoff_code, *, raw_state, browser_binding_secret,
):
    """Approve a browser-bound transaction and mint a distinct one-time code.

    The raw QR handoff is accepted only on this same-origin approval step.
    It is never copied into the OAuth authorization code or redirect.
    """
    if (
        isinstance(transaction_id, bool)
        or not isinstance(transaction_id, int) or transaction_id <= 0
        or not isinstance(raw_state, str)
        or not 1 <= len(raw_state) <= 512
        or any(unicodedata.category(char) == "Cc" for char in raw_state)
        or not isinstance(browser_binding_secret, str)
        or not re.fullmatch(r"[A-Za-z0-9_-]{32,128}", browser_binding_secret)
    ):
        raise TableContextInvalid("Guest authorization is unavailable.")

    try:
        with transaction.atomic():
            # Resolve and lock the live QR authority chain before locking the
            # OAuth transaction, avoiding reverse-order lock acquisition.
            handoff, _session, now = _locked_handoff(raw_handoff_code)
            auth_transaction = GuestOAuthAuthorizationTransaction.objects.select_for_update(
                of=("self",)
            ).filter(
                pk=transaction_id,
                expires_at__gt=now,
                approved_at__isnull=True,
                completed_at__isnull=True,
            ).first()
            binding_digest = hashlib.sha256(
                browser_binding_secret.encode("ascii")
            ).hexdigest()
            state_digest = hashlib.sha256(raw_state.encode("utf-8")).hexdigest()
            if (
                auth_transaction is None
                or not hmac.compare_digest(auth_transaction.state_digest, state_digest)
                or not hmac.compare_digest(
                    auth_transaction.browser_binding_digest, binding_digest,
                )
                or handoff.oauth_bound_at is None
                or handoff.oauth_client_id != auth_transaction.client_id
                or handoff.oauth_redirect_uri != auth_transaction.redirect_uri
                or handoff.oauth_code_challenge != auth_transaction.code_challenge
                or hasattr(handoff, "guest_oauth_authorization_code")
            ):
                raise TableContextInvalid("Guest authorization is unavailable.")

            raw_code, code_digest, code_key_version = DjangoSecretMaterial().issue("oauth_code")
            code_expiry = min(auth_transaction.expires_at, handoff.expires_at, now + timedelta(minutes=2))
            if code_expiry <= now:
                raise TableContextInvalid("Guest authorization is unavailable.")

            auth_transaction.approved_at = now
            auth_transaction.save(update_fields=("approved_at", "updated_at"))
            GuestOAuthAuthorizationCode.objects.create(
                authorization_transaction=auth_transaction,
                handoff_code=handoff,
                code_digest=code_digest,
                code_key_version=code_key_version,
                client_id=auth_transaction.client_id,
                redirect_uri=auth_transaction.redirect_uri,
                code_challenge=auth_transaction.code_challenge,
                scope=auth_transaction.scope,
                resource=auth_transaction.resource,
                expires_at=code_expiry,
            )
            return raw_code
    except TableContextInvalid:
        raise
    except Exception as exc:
        raise TableContextInvalid("Guest authorization is unavailable.") from exc


def redeem_guest_oauth_authorization_code(
    raw_authorization_code, *, client_id, redirect_uri, code_verifier,
):
    """Atomically redeem a separate OAuth code and its referenced QR handoff.

    The QR handoff is addressed only by its trusted database FK. Its raw value
    is neither stored in the OAuth records nor needed at token exchange time.
    """
    if (
        not isinstance(raw_authorization_code, str)
        or not re.fullmatch(r"[A-Za-z0-9_-]{43,128}", raw_authorization_code)
        or not isinstance(client_id, str) or not client_id
        or not isinstance(redirect_uri, str) or not redirect_uri
        or not isinstance(code_verifier, str) or not _PKCE_VERIFIER_RE.fullmatch(code_verifier)
    ):
        raise TableContextInvalid("Guest authorization is unavailable.")

    # Resolve the opaque code using the same versioned HMAC keyring used by table credentials.
    code_digests = DjangoSecretMaterial().candidates("oauth_code", raw_authorization_code)
    # RFC 7636 requires S256 for PKCE; replacing this with a password hash would break the protocol.
    # lgtm[py/weak-sensitive-data-hashing] -- this is protocol-mandated PKCE S256, not password storage.
    verifier_digest = base64.urlsafe_b64encode(
        hashlib.sha256(code_verifier.encode("ascii")).digest()
    ).rstrip(b"=").decode("ascii")

    try:
        with transaction.atomic():
            code_locator = GuestOAuthAuthorizationCode.objects.filter(
                code_digest__in=code_digests, consumed_at__isnull=True,
                expires_at__gt=timezone.now(),
            ).values("pk", "handoff_code_id").first()
            if code_locator is None:
                raise TableContextInvalid("Guest authorization is unavailable.")

            handoff, session, now = _locked_handoff_by_id(code_locator["handoff_code_id"])

            # Lock OAuth rows only after the authority chain, preserving the
            # Business → Table → QR → Session → Handoff lock order.
            code = GuestOAuthAuthorizationCode.objects.select_for_update(of=("self",)).filter(
                pk=code_locator["pk"], code_digest__in=code_digests,
                handoff_code_id=handoff.pk, consumed_at__isnull=True,
                expires_at__gt=now,
            ).first()
            if code is None:
                raise TableContextInvalid("Guest authorization is unavailable.")
            auth_transaction = GuestOAuthAuthorizationTransaction.objects.select_for_update(
                of=("self",)
            ).filter(
                pk=code.authorization_transaction_id,
                client_id=client_id,
                redirect_uri=redirect_uri,
                expires_at__gt=now,
                approved_at__isnull=False,
                completed_at__isnull=True,
            ).first()
            if auth_transaction is None:
                raise TableContextInvalid("Guest authorization is unavailable.")

            if (
                code.client_id != client_id
                or code.redirect_uri != redirect_uri
                or code.code_challenge != verifier_digest
                or code.scope != auth_transaction.scope
                or code.resource != auth_transaction.resource
                or code.code_challenge != auth_transaction.code_challenge
                or handoff.oauth_bound_at is None
                or handoff.oauth_client_id != client_id
                or handoff.oauth_redirect_uri != redirect_uri
                or handoff.oauth_code_challenge != verifier_digest
            ):
                raise TableContextInvalid("Guest authorization is unavailable.")

            # Issue only a server-side session digest. The raw bearer never
            # leaves this service and is not included in the OAuth token result.
            _raw_session, session_digest, key_version = DjangoSecretMaterial().issue("session")
            handoff.consumed_at = now
            handoff.save(update_fields=("consumed_at", "updated_at"))
            session.session_token_digest = session_digest
            session.session_key_version = key_version
            session.token_issued_at = now
            session.save(update_fields=(
                "session_token_digest", "session_key_version", "token_issued_at", "updated_at",
            ))
            code.consumed_at = now
            code.save(update_fields=("consumed_at", "updated_at"))
            auth_transaction.completed_at = now
            auth_transaction.save(update_fields=("completed_at", "updated_at"))

            return OAuthGuestSessionBinding(
                table_session_id=session.pk,
                expires_at=session.expires_at,
            )
    except TableContextInvalid:
        raise
    except Exception as exc:
        raise TableContextInvalid("Guest authorization is unavailable.") from exc
