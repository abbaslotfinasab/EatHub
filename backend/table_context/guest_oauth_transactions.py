"""Creation of short-lived, browser-bound Guest OAuth authorization transactions.

This module is deliberately provider-neutral. Callers must supply the trusted
client registry and issuer resource policy; no Django settings or environment
variables are read at import time.
"""
from __future__ import annotations

from collections.abc import Collection, Mapping
from dataclasses import dataclass
from datetime import timedelta
import hashlib
import re
import secrets
from typing import Callable
import unicodedata

from django.db import IntegrityError, transaction
from django.utils import timezone

from table_context.models import GuestOAuthAuthorizationTransaction


GUEST_MENU_READ_SCOPE = "guest.menu.read"
MAX_TRANSACTION_TTL = timedelta(minutes=5)
_STATE_MAX_LENGTH = 512
_CLIENT_ID_MAX_LENGTH = 128
_REDIRECT_URI_MAX_LENGTH = 2048
_RESOURCE_MAX_LENGTH = 2048
_PKCE_CHALLENGE_RE = re.compile(r"^[A-Za-z0-9_-]{43}$")
_BROWSER_BINDING_RE = re.compile(r"^[A-Za-z0-9_-]{43,128}$")


class GuestOAuthTransactionError(ValueError):
    """Generic invalid or unavailable Guest OAuth authorization request."""


@dataclass(frozen=True, slots=True)
class GuestOAuthTransactionStart:
    """One-time start result; browser secret is returned only to the same-origin view."""

    transaction_id: int
    browser_binding_secret: str
    expires_at: object


def _valid_opaque_state(value: object) -> bool:
    return (
        isinstance(value, str)
        and 1 <= len(value) <= _STATE_MAX_LENGTH
        and not any(unicodedata.category(char) == "Cc" for char in value)
    )


def _valid_https_redirect(value: object) -> bool:
    if (
        not isinstance(value, str)
        or not value
        or value != value.strip()
        or len(value) > _REDIRECT_URI_MAX_LENGTH
    ):
        return False
    from urllib.parse import urlsplit

    try:
        parsed = urlsplit(value)
        parsed.port
    except ValueError:
        return False
    return (
        parsed.scheme == "https"
        and bool(parsed.hostname)
        and parsed.username is None
        and parsed.password is None
        and not parsed.fragment
    )


def create_guest_oauth_authorization_transaction(
    *,
    client_id: str,
    redirect_uri: str,
    state: str,
    code_challenge: str,
    code_challenge_method: str,
    scope: str,
    resource: str,
    registered_clients: Mapping[str, Collection[str]],
    expected_resource: str,
    browser_binding_secret_factory: Callable[[], str] = lambda: secrets.token_urlsafe(32),
    now=None,
) -> GuestOAuthTransactionStart:
    """Validate a public-client request and persist only state/browser digests.

    The registry and expected resource are explicit trusted dependencies. The
    browser binding secret must be placed in a Secure, HttpOnly, SameSite
    same-origin cookie by the HTTP adapter; it is never part of a redirect.
    """
    if (
        not isinstance(client_id, str)
        or not client_id
        or client_id != client_id.strip()
        or len(client_id) > _CLIENT_ID_MAX_LENGTH
        or not isinstance(registered_clients, Mapping)
        or client_id not in registered_clients
        or not isinstance(registered_clients.get(client_id), Collection)
        or isinstance(registered_clients.get(client_id), (str, bytes))
        or not _valid_https_redirect(redirect_uri)
        or redirect_uri not in registered_clients[client_id]
        or not _valid_opaque_state(state)
        or not isinstance(code_challenge, str)
        or not _PKCE_CHALLENGE_RE.fullmatch(code_challenge)
        or code_challenge_method != "S256"
        or scope != GUEST_MENU_READ_SCOPE
        or not isinstance(resource, str)
        or not resource
        or len(resource) > _RESOURCE_MAX_LENGTH
        or resource != expected_resource
        or not isinstance(expected_resource, str)
        or not expected_resource
        or not callable(browser_binding_secret_factory)
    ):
        raise GuestOAuthTransactionError("Guest authorization request is unavailable.")

    browser_secret = browser_binding_secret_factory()
    if (
        not isinstance(browser_secret, str)
        or not _BROWSER_BINDING_RE.fullmatch(browser_secret)
    ):
        raise GuestOAuthTransactionError("Guest authorization request is unavailable.")

    current_time = now or timezone.now()
    expires_at = current_time + MAX_TRANSACTION_TTL
    state_digest = hashlib.sha256(state.encode("utf-8")).hexdigest()
    browser_digest = hashlib.sha256(browser_secret.encode("ascii")).hexdigest()

    try:
        with transaction.atomic():
            record = GuestOAuthAuthorizationTransaction.objects.create(
                state_digest=state_digest,
                browser_binding_digest=browser_digest,
                client_id=client_id,
                redirect_uri=redirect_uri,
                code_challenge=code_challenge,
                scope=scope,
                resource=resource,
                expires_at=expires_at,
            )
    except IntegrityError as exc:
        # A duplicate state digest is not distinguishable to the caller.
        raise GuestOAuthTransactionError(
            "Guest authorization request is unavailable."
        ) from exc

    return GuestOAuthTransactionStart(
        transaction_id=record.pk,
        browser_binding_secret=browser_secret,
        expires_at=record.expires_at,
    )
