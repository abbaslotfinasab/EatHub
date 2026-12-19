"""Transactional lifecycle for EatHub-owned OAuth signing keys.

Private key material is authenticated-encrypted before persistence. This module
does not configure production secrets or mount any production endpoint.
"""
from __future__ import annotations

import base64
import re
from datetime import timedelta

from cryptography.hazmat.primitives.asymmetric.rsa import RSAPublicNumbers
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import connection, transaction
from django.utils import timezone

from mcp_oauth_server.models import (
    OAuthSigningKey, OAuthSigningKeyAuditEvent, OAuthSigningKeyRotationAuditEvent,
)
from mcp_oauth_server.signing import SigningConfigurationError, load_active_signing_key
from mcp_oauth_server.signing_key_encryption import (
    decrypt_private_key, encrypt_private_key, SigningKeyEncryptionError,
    active_root_key_version, ensure_root_key_version_available,
    acquire_signing_key_ring_shared_lock, acquire_signing_key_ring_exclusive_lock,
)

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
def stage_signing_key(*, actor, key_id: str, public_jwk: dict, private_key_pem: str | bytes):
    """Validate a private/public pair and persist only authenticated ciphertext."""
    _require_operator(actor)
    acquire_signing_key_ring_shared_lock()
    root_key_version = active_root_key_version()
    jwk = validate_public_jwk(key_id=key_id, public_jwk=public_jwk)
    try:
        signing_key = load_active_signing_key(
            private_key_pem=private_key_pem, key_id=key_id, algorithm="RS256",
        )
    except (TypeError, ValueError, SigningConfigurationError) as exc:
        raise OAuthSigningKeyLifecycleError("The supplied private signing key could not be validated.") from exc
    if signing_key.public_jwk != jwk:
        raise OAuthSigningKeyLifecycleError("The supplied private key does not match the public JWK.")
    try:
        encrypted_private_key, encryption_key_version = encrypt_private_key(
            private_key_pem=private_key_pem, key_id=key_id, algorithm="RS256",
            root_key_version=root_key_version,
        )
    except Exception as exc:
        raise OAuthSigningKeyLifecycleError("The signing key could not be encrypted with the runtime root key.") from exc
    key = OAuthSigningKey(
        key_id=key_id,
        algorithm="RS256",
        public_jwk=jwk,
        encrypted_private_key=encrypted_private_key,
        encryption_key_version=encryption_key_version,
        root_key_version=root_key_version,
        status=OAuthSigningKey.Status.STAGED,
        created_by=actor,
    )
    key.full_clean()
    key.save()
    OAuthSigningKeyAuditEvent.objects.create(
        key=key, actor=actor, action="staged",
        details={"algorithm": "RS256", "private_key_encrypted_at_rest": True,
                 "encryption_key_version": encryption_key_version,
                 "root_key_version": root_key_version},
    )
    return key


@transaction.atomic
def activate_signing_key(*, actor, key_id: str, now=None):
    """Authenticate/decrypt staged key material, then atomically activate it."""
    _require_operator(actor)
    acquire_signing_key_ring_shared_lock()
    current_time = now or timezone.now()
    key = OAuthSigningKey.objects.select_for_update().get(key_id=key_id)
    if key.status != OAuthSigningKey.Status.STAGED:
        raise OAuthSigningKeyLifecycleError("Only staged signing keys can be activated.")
    try:
        private_material = decrypt_private_key(
            encrypted_private_key=key.encrypted_private_key,
            key_id=key.key_id,
            algorithm=key.algorithm,
            version=key.encryption_key_version,
            root_key_version=key.root_key_version,
        )
        resolved = load_active_signing_key(
            private_key_pem=private_material, key_id=key.key_id, algorithm=key.algorithm,
        )
    except (TypeError, ValueError, SigningConfigurationError, SigningKeyEncryptionError) as exc:
        raise OAuthSigningKeyLifecycleError("Stored signing-key ciphertext could not be authenticated and validated.") from exc
    if resolved.public_jwk != key.public_jwk:
        raise OAuthSigningKeyLifecycleError("Decrypted private key does not match the staged public JWK.")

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
        details={"algorithm": "RS256", "encryption_key_version": key.encryption_key_version},
    )
    return key


@transaction.atomic
def retire_verify_only_signing_key(*, actor, key_id: str, now=None):
    """Stop publishing an old key only after its token/cache overlap has elapsed."""
    _require_operator(actor)
    acquire_signing_key_ring_shared_lock()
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
    acquire_signing_key_ring_shared_lock()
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
    key.encrypted_private_key = ""
    key.full_clean()
    # Emergency revocation destroys the persisted private ciphertext. This is a
    # narrowly scoped security transition, not a general model immutability bypass.
    OAuthSigningKey.objects.filter(pk=key.pk).update(
        status=OAuthSigningKey.Status.REVOKED,
        retired_by=actor,
        retired_at=current_time,
        revoked_at=current_time,
        encrypted_private_key="",
        updated_at=current_time,
    )
    OAuthSigningKeyAuditEvent.objects.create(
        key=key, actor=actor, action="emergency_revoked",
        details={"reason": reason, "private_material_destroyed": True},
    )
    return key


def get_published_public_jwks():
    """Return only public JWKs for active and overlap verification keys."""
    keys = OAuthSigningKey.objects.filter(
        status__in=(OAuthSigningKey.Status.ACTIVE, OAuthSigningKey.Status.VERIFY_ONLY)
    ).order_by("key_id")
    return {"keys": [validate_public_jwk(key_id=key.key_id, public_jwk=key.public_jwk) for key in keys]}



@transaction.atomic
def reencrypt_signing_keys_for_root_rotation(
    *, actor, source_root_key_version: int, target_root_key_version: int,
):
    """Atomically re-encrypt every retained key under the configured target root.

    Both root keys must be present in the protected runtime keyring. The target
    must be the configured active write version and differ from the source. This
    supports both forward rotation and an audited rollback while both keys exist.
    The PostgreSQL exclusive advisory lock blocks issuance and lifecycle writes.
    """
    _require_operator(actor)
    if connection.vendor != "postgresql":
        raise OAuthSigningKeyLifecycleError("Root-key rotation is supported only on PostgreSQL.")
    if (
        isinstance(source_root_key_version, bool)
        or not isinstance(source_root_key_version, int)
        or source_root_key_version < 1
        or isinstance(target_root_key_version, bool)
        or not isinstance(target_root_key_version, int)
        or target_root_key_version == source_root_key_version
    ):
        raise OAuthSigningKeyLifecycleError("Distinct positive source/target root-key versions are required.")
    try:
        ensure_root_key_version_available(source_root_key_version)
        ensure_root_key_version_available(target_root_key_version)
        if active_root_key_version() != target_root_key_version:
            raise OAuthSigningKeyLifecycleError("The target root-key version must be the configured active write version.")
    except OAuthSigningKeyLifecycleError:
        raise
    except Exception as exc:
        raise OAuthSigningKeyLifecycleError("The required runtime root-key versions are unavailable.") from exc

    acquire_signing_key_ring_exclusive_lock()
    rows = list(
        OAuthSigningKey.objects.select_for_update()
        .exclude(encrypted_private_key="")
        .order_by("pk")
    )
    changed = 0
    now = timezone.now()
    for row in rows:
        if row.root_key_version == target_root_key_version:
            continue
        if row.root_key_version != source_root_key_version:
            raise OAuthSigningKeyLifecycleError(
                "The signing-key ring contains a root-key version outside the requested rotation pair."
            )
        try:
            plaintext = decrypt_private_key(
                encrypted_private_key=row.encrypted_private_key,
                key_id=row.key_id,
                algorithm=row.algorithm,
                version=row.encryption_key_version,
                root_key_version=source_root_key_version,
            )
            original = load_active_signing_key(
                private_key_pem=plaintext, key_id=row.key_id, algorithm=row.algorithm,
            )
            if original.public_jwk != row.public_jwk:
                raise SigningKeyEncryptionError("stored private/public key pair mismatch")
            new_ciphertext, format_version = encrypt_private_key(
                private_key_pem=plaintext,
                key_id=row.key_id,
                algorithm=row.algorithm,
                root_key_version=target_root_key_version,
            )
            verified_plaintext = decrypt_private_key(
                encrypted_private_key=new_ciphertext,
                key_id=row.key_id,
                algorithm=row.algorithm,
                version=format_version,
                root_key_version=target_root_key_version,
            )
            verified = load_active_signing_key(
                private_key_pem=verified_plaintext, key_id=row.key_id, algorithm=row.algorithm,
            )
            if verified.public_jwk != row.public_jwk or format_version != 2:
                raise SigningKeyEncryptionError("reencrypted private/public key pair mismatch")
        except Exception as exc:
            raise OAuthSigningKeyLifecycleError(
                "A retained signing key failed authentication or pair verification; rotation was rolled back."
            ) from exc

        # Deliberately bypass model.save() only inside this narrowly scoped,
        # audited service while holding the exclusive ring lock and row lock.
        updated = OAuthSigningKey.objects.filter(pk=row.pk).update(
            encrypted_private_key=new_ciphertext,
            encryption_key_version=format_version,
            root_key_version=target_root_key_version,
            updated_at=now,
        )
        if updated != 1:
            raise OAuthSigningKeyLifecycleError("A signing-key row changed during root-key rotation.")
        OAuthSigningKeyAuditEvent.objects.create(
            key=row,
            actor=actor,
            action="root_key_reencrypted",
            details={
                "source_root_key_version": source_root_key_version,
                "target_root_key_version": target_root_key_version,
                "ciphertext_format_version": format_version,
            },
        )
        changed += 1

    run_event = OAuthSigningKeyRotationAuditEvent.objects.create(
        actor=actor,
        action="root_key_rotation_completed",
        source_root_key_version=source_root_key_version,
        target_root_key_version=target_root_key_version,
        changed_key_count=changed,
    )
    return {
        "source_root_key_version": source_root_key_version,
        "target_root_key_version": target_root_key_version,
        "changed_key_count": changed,
        "audit_event_id": run_event.pk,
    }
