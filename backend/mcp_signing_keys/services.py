"""Canonical signing-key persistence operations and public JWKS projection."""
from __future__ import annotations

import base64
from datetime import timedelta
import re

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.rsa import RSAPrivateKey, RSAPublicNumbers
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.utils import timezone

from .encryption import decrypt_private_key, encrypt_private_key
from .models import SigningKey, SigningKeyAuditEvent

_KEY_ID = re.compile(r"^[A-Za-z0-9._-]{1,128}$")
_B64URL = re.compile(r"^[A-Za-z0-9_-]+$")
_FIELDS = {"kty", "use", "alg", "kid", "n", "e"}


def _require_operator(actor):
    if not getattr(actor, "is_authenticated", False) or not actor.has_perm("mcp_signing_keys.manage_signing_keys"):
        raise PermissionDenied("A dedicated signing-key operator permission is required.")


def _uint(value):
    if not isinstance(value, str) or not _B64URL.fullmatch(value):
        raise ValidationError("RSA JWK integers must be canonical unpadded base64url.")
    raw = base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))
    number = int.from_bytes(raw, "big")
    canonical = base64.urlsafe_b64encode(number.to_bytes((number.bit_length() + 7) // 8, "big")).rstrip(b"=").decode("ascii") if number > 0 else ""
    if canonical != value:
        raise ValidationError("RSA JWK integer encoding is not canonical.")
    return number


def validate_public_jwk(*, key_id, public_jwk):
    if not isinstance(key_id, str) or not _KEY_ID.fullmatch(key_id) or not isinstance(public_jwk, dict) or set(public_jwk) != _FIELDS:
        raise ValidationError("A valid key ID and exact public RSA JWK are required.")
    if (public_jwk.get("kty"), public_jwk.get("use"), public_jwk.get("alg"), public_jwk.get("kid")) != ("RSA", "sig", "RS256", key_id):
        raise ValidationError("Public JWK metadata does not match the signing key.")
    try:
        public_key = RSAPublicNumbers(_uint(public_jwk["e"]), _uint(public_jwk["n"])).public_key()
    except (ValueError, TypeError) as exc:
        raise ValidationError("Public RSA JWK is malformed.") from exc
    if public_key.key_size < 2048:
        raise ValidationError("RSA signing keys must be at least 2048 bits.")
    return dict(public_jwk)


@transaction.atomic
def stage_signing_key(*, actor, key_id, public_jwk, private_key_pem):
    _require_operator(actor)
    jwk = validate_public_jwk(key_id=key_id, public_jwk=public_jwk)
    try:
        private_key = serialization.load_pem_private_key(
            private_key_pem.encode("utf-8") if isinstance(private_key_pem, str) else private_key_pem,
            password=None,
        )
    except (TypeError, ValueError) as exc:
        raise ValidationError("The supplied PEM private key is invalid.") from exc
    if not isinstance(private_key, RSAPrivateKey) or private_key.key_size < 2048:
        raise ValidationError("Only RSA private keys of at least 2048 bits are accepted.")
    numbers = private_key.public_key().public_numbers()
    actual = {
        "kty": "RSA", "use": "sig", "alg": "RS256", "kid": key_id,
        "n": base64.urlsafe_b64encode(numbers.n.to_bytes((numbers.n.bit_length()+7)//8, "big")).rstrip(b"=").decode("ascii"),
        "e": base64.urlsafe_b64encode(numbers.e.to_bytes((numbers.e.bit_length()+7)//8, "big")).rstrip(b"=").decode("ascii"),
    }
    if actual != jwk:
        raise ValidationError("The supplied private key does not match its public JWK.")
    ciphertext, version = encrypt_private_key(private_key_pem=private_key_pem, key_id=key_id)
    key = SigningKey(key_id=key_id, algorithm="RS256", public_jwk=jwk, encrypted_private_key=ciphertext,
                     encryption_key_version=version, status=SigningKey.Status.STAGED, created_by=actor)
    key.full_clean()
    key.save()
    SigningKeyAuditEvent.objects.create(key=key, actor=actor, action="staged",
        details={"algorithm": "RS256", "private_key_encrypted_at_rest": True, "encryption_key_version": version})
    return key


@transaction.atomic
def activate_signing_key(*, actor, key_id, now=None):
    _require_operator(actor)
    current_time = now or timezone.now()
    key = SigningKey.objects.select_for_update().get(key_id=key_id)
    if key.status != SigningKey.Status.STAGED:
        raise ValidationError("Only staged signing keys can be activated.")
    previous_keys = list(SigningKey.objects.select_for_update().filter(status=SigningKey.Status.ACTIVE))
    for previous in previous_keys:
        previous.status = SigningKey.Status.VERIFY_ONLY
        previous.verify_until = current_time + timedelta(minutes=30)
        previous.full_clean()
        previous.save(update_fields=["status", "verify_until", "updated_at"])
        SigningKeyAuditEvent.objects.create(key=previous, actor=actor, action="verify_only",
            details={"verify_until": previous.verify_until.isoformat()})
    key.status = SigningKey.Status.ACTIVE
    key.activated_by = actor
    key.activated_at = current_time
    key.full_clean()
    key.save(update_fields=["status", "activated_by", "activated_at", "updated_at"])
    SigningKeyAuditEvent.objects.create(key=key, actor=actor, action="activated")
    return key


def get_published_public_jwks(*, now=None):
    current_time = now or timezone.now()
    keys = SigningKey.objects.filter(status=SigningKey.Status.ACTIVE).order_by("key_id")
    keys = list(keys) + list(SigningKey.objects.filter(status=SigningKey.Status.VERIFY_ONLY, verify_until__gt=current_time).order_by("key_id"))
    ids = [key.key_id for key in keys]
    if len(ids) != len(set(ids)):
        raise ValidationError("Published JWKS contains duplicate key IDs.")
    return {"keys": [validate_public_jwk(key_id=key.key_id, public_jwk=key.public_jwk) for key in keys]}



def load_active_private_key(*, key_id):
    """Decrypt and validate the currently active private key for token signing."""
    key = SigningKey.objects.get(key_id=key_id, status=SigningKey.Status.ACTIVE)
    pem = decrypt_private_key(
        encrypted_private_key=key.encrypted_private_key,
        key_id=key.key_id,
        algorithm=key.algorithm,
        version=key.encryption_key_version,
    )
    try:
        private_key = serialization.load_pem_private_key(pem, password=None)
    except (TypeError, ValueError) as exc:
        raise ValidationError("Persisted signing-key ciphertext did not contain a valid private key.") from exc
    if not isinstance(private_key, RSAPrivateKey) or private_key.key_size < 2048:
        raise ValidationError("Persisted signing key is not a supported RSA private key.")
    numbers = private_key.public_key().public_numbers()
    actual = {
        "kty": "RSA", "use": "sig", "alg": "RS256", "kid": key.key_id,
        "n": base64.urlsafe_b64encode(numbers.n.to_bytes((numbers.n.bit_length()+7)//8, "big")).rstrip(b"=").decode("ascii"),
        "e": base64.urlsafe_b64encode(numbers.e.to_bytes((numbers.e.bit_length()+7)//8, "big")).rstrip(b"=").decode("ascii"),
    }
    if actual != key.public_jwk:
        raise ValidationError("Decrypted signing key does not match its stored public JWK.")
    return private_key


@transaction.atomic
def rewrap_signing_key(*, actor, key_id):
    """Re-encrypt one stored private key under the active root-key version.

    The RSA identity and lifecycle state are unchanged. Repeated calls are
    safe: a key already encrypted under the active version is returned as-is.
    """
    from django.db import connection

    if connection.vendor != "postgresql":
        raise ValidationError("Signing-key root rewrap requires PostgreSQL trigger enforcement.")
    _require_operator(actor)
    key = SigningKey.objects.select_for_update().get(key_id=key_id)
    # Resolve active configuration before decrypting or writing anything.
    from .encryption import get_active_root_key_version

    active_version = get_active_root_key_version()
    if key.encryption_key_version == active_version:
        return key

    old_version = key.encryption_key_version
    plaintext = decrypt_private_key(
        encrypted_private_key=key.encrypted_private_key,
        key_id=key.key_id,
        algorithm=key.algorithm,
        version=old_version,
    )
    try:
        private_key = serialization.load_pem_private_key(plaintext, password=None)
    except (TypeError, ValueError) as exc:
        raise ValidationError("Stored signing-key ciphertext is not a valid private key.") from exc
    if not isinstance(private_key, RSAPrivateKey) or private_key.key_size < 2048:
        raise ValidationError("Stored signing key is not a supported RSA private key.")
    numbers = private_key.public_key().public_numbers()
    actual = {
        "kty": "RSA", "use": "sig", "alg": "RS256", "kid": key.key_id,
        "n": base64.urlsafe_b64encode(numbers.n.to_bytes((numbers.n.bit_length()+7)//8, "big")).rstrip(b"=").decode("ascii"),
        "e": base64.urlsafe_b64encode(numbers.e.to_bytes((numbers.e.bit_length()+7)//8, "big")).rstrip(b"=").decode("ascii"),
    }
    if actual != key.public_jwk:
        raise ValidationError("Decrypted signing key does not match its stored public JWK.")

    new_ciphertext, persisted_version = encrypt_private_key(
        private_key_pem=plaintext,
        key_id=key.key_id,
        algorithm=key.algorithm,
    )
    if persisted_version != active_version:
        raise ValidationError("Active root-key version changed during signing-key rewrap.")

    # The DB trigger permits this exact cryptographic-material-only update
    # only when the transaction also writes its matching audit event.
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT set_config('eathub.signing_key_rewrap_key_id', %s, true), "
            "set_config('eathub.signing_key_rewrap_actor_id', %s, true)",
            [key.key_id, str(actor.pk)],
        )
    SigningKey.objects.filter(pk=key.pk).update(
        encrypted_private_key=new_ciphertext,
        encryption_key_version=persisted_version,
        updated_at=timezone.now(),
    )
    SigningKeyAuditEvent.objects.create(
        key=key,
        actor=actor,
        action="root_key_rewrapped",
        details={"from_version": old_version, "to_version": persisted_version},
    )
    key.refresh_from_db(fields=["encrypted_private_key", "encryption_key_version", "updated_at"])
    return key
