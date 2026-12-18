"""Transactional lifecycle for EatHub-owned OAuth signing keys.

Private key material is resolved from an injected secret-manager adapter and is
never persisted by this module. This module does not configure a provider or
mount any production endpoint.
"""
from __future__ import annotations

import base64
import re
from datetime import timedelta
from typing import Callable

from cryptography.hazmat.primitives.asymmetric.rsa import RSAPublicNumbers
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.utils import timezone

from mcp_oauth_server.models import OAuthSigningKey, OAuthSigningKeyAuditEvent
from mcp_oauth_server.signing import SigningConfigurationError, load_active_signing_key

_VERIFY_OVERLAP_SECONDS = 1800
_PUBLIC_JWK_FIELDS = {"kty", "use", "alg", "kid", "n", "e"}
_KEY_ID_PATTERN = re.compile(r"^[A-Za-z0-9._-]{1,128}$")
_BASE64URL_PATTERN = re.compile(r"^[A-Za-z0-9_-]+$")


class OAuthSigningKeyLifecycleError(ValidationError):
    """Raised when a signing-key lifecycle transition is invalid."""


def _require_operator(actor):
    if not getattr(actor, "is_authenticated", False) or not actor.has_perm("mcp_oauth_server.manage_oauth_signing_keys"):
        raise PermissionDenied("Only authenticated operators with the dedicated signing-key permission may manage signing keys.")


def _decode_uint(value: str) -> int:
    if not isinstance(value, str) or not _BASE64URL_PATTERN.fullmatch(value):
        raise OAuthSigningKeyLifecycleError("RSA JWK integers must be unpadded base64url strings.")
    try:
        raw = base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))
        number = int.from_bytes(raw, "big")
    except (ValueError, TypeError) as exc:
        raise OAuthSigningKeyLifecycleError("RSA JWK integer encoding is invalid.") from exc
    if number <= 0:
        raise OAuthSigningKeyLifecycleError("RSA JWK integers must be positive.")
    canonical = base64.urlsafe_b64encode(number.to_bytes((number.bit_length() + 7) // 8, "big")).rstrip(b"=").decode("ascii")
    if canonical != value:
        raise OAuthSigningKeyLifecycleError("RSA JWK integers must use canonical base64url encoding.")
    return number


def validate_public_jwk(*, key_id: str, public_jwk: dict) -> dict:
    if not isinstance(key_id, str) or not _KEY_ID_PATTERN.fullmatch(key_id):
        raise OAuthSigningKeyLifecycleError("A bounded immutable key ID is required.")
    if not isinstance(public_jwk, dict) or set(public_jwk) != _PUBLIC_JWK_FIELDS:
        raise OAuthSigningKeyLifecycleError("Only the exact public RSA JWK fields are accepted.")
    if (
        public_jwk.get("kty") != "RSA" or public_jwk.get("use") != "sig"
        or public_jwk.get("alg") != "RS256" or public_jwk.get("kid") != key_id
    ):
        raise OAuthSigningKeyLifecycleError("The JWK metadata must identify this RS256 signing key.")
    try:
        numbers = RSAPublicNumbers(
            _decode_uint(public_jwk["e"]), _decode_uint(public_jwk["n"])
        )
        public_key = numbers.public_key()
    except (ValueError, TypeError) as exc:
        raise OAuthSigningKeyLifecycleError("The public RSA key is malformed.") from exc
    if public_key.key_size < 2048:
        raise OAuthSigningKeyLifecycleError("RSA signing keys must be at least 2048 bits.")
    return dict(public_jwk)


@transaction.atomic
def stage_signing_key(*, actor, key_id: str, public_jwk: dict, secret_reference: str):
    """Register public metadata and an immutable secret-manager version reference."""
    _require_operator(actor)
    if (
        not isinstance(secret_reference, str) or not secret_reference.strip()
        or secret_reference != secret_reference.strip()
        or "PRIVATE KEY" in secret_reference
    ):
        raise OAuthSigningKeyLifecycleError("A secret-manager version reference is required; private key material is forbidden.")
    jwk = validate_public_jwk(key_id=key_id, public_jwk=public_jwk)
    key = OAuthSigningKey(
        key_id=key_id,
        algorithm="RS256",
        public_jwk=jwk,
        secret_reference=secret_reference,
        status=OAuthSigningKey.Status.STAGED,
        created_by=actor,
    )
    key.full_clean()
    key.save()
    OAuthSigningKeyAuditEvent.objects.create(
        key=key, actor=actor, action="staged",
        details={"algorithm": "RS256", "secret_reference_configured": True},
    )
    return key


@transaction.atomic
def activate_signing_key(
    *, actor, key_id: str, private_key_resolver: Callable[[str], str | bytes],
    now=None,
):
    """Verify staged private material, publish it as active, and overlap the prior key."""
    _require_operator(actor)
    if not callable(private_key_resolver):
        raise OAuthSigningKeyLifecycleError("A trusted secret-manager resolver is required.")
    current_time = now or timezone.now()
    key = OAuthSigningKey.objects.select_for_update().get(key_id=key_id)
    if key.status != OAuthSigningKey.Status.STAGED:
        raise OAuthSigningKeyLifecycleError("Only staged signing keys can be activated.")
    try:
        private_material = private_key_resolver(key.secret_reference)
        resolved = load_active_signing_key(
            private_key_pem=private_material, key_id=key.key_id, algorithm=key.algorithm,
        )
    except (TypeError, ValueError, SigningConfigurationError) as exc:
        raise OAuthSigningKeyLifecycleError("Secret-manager key material could not be validated.") from exc
    if resolved.public_jwk != key.public_jwk:
        raise OAuthSigningKeyLifecycleError("Resolved private key does not match the staged public JWK.")

    previous_keys = list(
        OAuthSigningKey.objects.select_for_update().filter(status=OAuthSigningKey.Status.ACTIVE)
    )
    for previous in previous_keys:
        previous.status = OAuthSigningKey.Status.VERIFY_ONLY
        previous.verify_until = current_time + timedelta(seconds=_VERIFY_OVERLAP_SECONDS)
        previous.full_clean()
        previous.save(update_fields=["status", "verify_until", "updated_at"])
        OAuthSigningKeyAuditEvent.objects.create(
            key=previous, actor=actor, action="moved_to_verify_only",
            details={"verify_until": previous.verify_until.isoformat(), "overlap_seconds": _VERIFY_OVERLAP_SECONDS},
        )

    key.status = OAuthSigningKey.Status.ACTIVE
    key.activated_by = actor
    key.activated_at = current_time
    key.verify_until = None
    key.full_clean()
    key.save(update_fields=["status", "activated_by", "activated_at", "verify_until", "updated_at"])
    OAuthSigningKeyAuditEvent.objects.create(
        key=key, actor=actor, action="activated",
        details={"algorithm": "RS256"},
    )
    return key


@transaction.atomic
def retire_verify_only_signing_key(*, actor, key_id: str, now=None):
    """Stop publishing an old key only after its token/cache overlap has elapsed."""
    _require_operator(actor)
    current_time = now or timezone.now()
    key = OAuthSigningKey.objects.select_for_update().get(key_id=key_id)
    if key.status != OAuthSigningKey.Status.VERIFY_ONLY:
        raise OAuthSigningKeyLifecycleError("Only verify-only signing keys can be retired.")
    if key.verify_until is None or current_time < key.verify_until:
        raise OAuthSigningKeyLifecycleError("The signing-key verification overlap has not elapsed.")
    key.status = OAuthSigningKey.Status.RETIRED
    key.retired_by = actor
    key.retired_at = current_time
    key.full_clean()
    key.save(update_fields=["status", "retired_by", "retired_at", "updated_at"])
    OAuthSigningKeyAuditEvent.objects.create(key=key, actor=actor, action="retired")
    return key


@transaction.atomic
def emergency_revoke_signing_key(*, actor, key_id: str, reason: str, now=None):
    """Immediately remove a compromised key from the published verification set."""
    _require_operator(actor)
    if not isinstance(reason, str) or not reason.strip() or len(reason) > 500:
        raise OAuthSigningKeyLifecycleError("A bounded emergency-revocation reason is required.")
    current_time = now or timezone.now()
    key = OAuthSigningKey.objects.select_for_update().get(key_id=key_id)
    if key.status not in {OAuthSigningKey.Status.ACTIVE, OAuthSigningKey.Status.VERIFY_ONLY}:
        raise OAuthSigningKeyLifecycleError("Only published signing keys can be emergency-revoked.")
    key.status = OAuthSigningKey.Status.REVOKED
    key.retired_by = actor
    key.retired_at = current_time
    key.revoked_at = current_time
    key.full_clean()
    key.save(update_fields=["status", "retired_by", "retired_at", "revoked_at", "updated_at"])
    OAuthSigningKeyAuditEvent.objects.create(
        key=key, actor=actor, action="emergency_revoked", details={"reason": reason},
    )
    return key


def get_published_public_jwks():
    """Return only public JWKs for active and overlap verification keys."""
    keys = OAuthSigningKey.objects.filter(
        status__in=(OAuthSigningKey.Status.ACTIVE, OAuthSigningKey.Status.VERIFY_ONLY)
    ).order_by("key_id")
    return {"keys": [validate_public_jwk(key_id=key.key_id, public_jwk=key.public_jwk) for key in keys]}
