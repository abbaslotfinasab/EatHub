"""Backup manifest creation and isolated signing-key recovery verification.

Run these operations only against an isolated PostgreSQL restore. The manifest
contains inventory metadata and a backup digest, never key material.
"""
from __future__ import annotations

import base64
import hashlib
import json
from pathlib import Path
import re
from datetime import datetime, timezone as datetime_timezone

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.rsa import RSAPrivateKey
from django.core.exceptions import ValidationError
from django.db import connection
from django.db.migrations.recorder import MigrationRecorder
from django.utils import timezone

from .encryption import decrypt_private_key
from .models import SigningKey
from .services import get_published_public_jwks

_MANIFEST_SCHEMA_VERSION = 1
_ENVELOPE_PREFIXES = {"v1:": 1}
_BACKUP_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$")
_SHA256 = re.compile(r"^[0-9a-f]{64}$")


class RecoveryVerificationError(ValidationError):
    """A backup artifact or restored signing-key inventory failed verification."""


def _require_postgresql():
    if connection.vendor != "postgresql":
        raise RecoveryVerificationError(
            "Signing-key backup recovery verification requires PostgreSQL."
        )


def _schema_identifier() -> str:
    """Fingerprint the exact applied Django migration set on this database."""
    applied = sorted(
        f"{app_label}:{migration_name}"
        for app_label, migration_name in MigrationRecorder(connection).applied_migrations()
    )
    if not applied:
        raise RecoveryVerificationError("The restored database has no recorded Django migrations.")
    payload = json.dumps(applied, separators=(",", ":"), ensure_ascii=True).encode("ascii")
    return "django-migrations-sha256:" + hashlib.sha256(payload).hexdigest()


def _hash_artifact(path: str | Path) -> dict[str, int | str]:
    artifact = Path(path)
    if artifact.is_symlink() or not artifact.is_file():
        raise RecoveryVerificationError("Backup artifact must be a regular, non-symlink file.")
    digest = hashlib.sha256()
    size = 0
    try:
        with artifact.open("rb") as stream:
            while chunk := stream.read(1024 * 1024):
                digest.update(chunk)
                size += len(chunk)
    except OSError as exc:
        raise RecoveryVerificationError("Backup artifact could not be read.") from exc
    if size <= 0:
        raise RecoveryVerificationError("Backup artifact is empty.")
    return {"sha256": digest.hexdigest(), "size_bytes": size}


def _public_jwk_for_private_key(private_key: RSAPrivateKey, key_id: str) -> dict[str, str]:
    numbers = private_key.public_key().public_numbers()

    def encode(number: int) -> str:
        raw = number.to_bytes((number.bit_length() + 7) // 8, "big")
        return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")

    return {
        "kty": "RSA",
        "use": "sig",
        "alg": "RS256",
        "kid": key_id,
        "n": encode(numbers.n),
        "e": encode(numbers.e),
    }


def _verified_inventory(*, now=None) -> dict:
    _require_postgresql()
    keys = list(SigningKey.objects.order_by("key_id"))
    root_versions = set()
    envelope_versions = set()

    for key in keys:
        prefix = key.encrypted_private_key.partition(":")[0] + ":"
        envelope_version = _ENVELOPE_PREFIXES.get(prefix)
        if envelope_version is None:
            raise RecoveryVerificationError(
                f"Signing key {key.key_id} uses an unsupported ciphertext envelope."
            )
        envelope_versions.add(envelope_version)
        root_versions.add(key.encryption_key_version)

        try:
            plaintext = decrypt_private_key(
                encrypted_private_key=key.encrypted_private_key,
                key_id=key.key_id,
                algorithm=key.algorithm,
                version=key.encryption_key_version,
            )
        except Exception as exc:
            raise RecoveryVerificationError(
                f"Signing key {key.key_id} could not be authenticated with its recorded root-key version."
            ) from exc
        try:
            private_key = serialization.load_pem_private_key(plaintext, password=None)
        except (TypeError, ValueError) as exc:
            raise RecoveryVerificationError(
                f"Signing key {key.key_id} did not decrypt to a valid private key."
            ) from exc
        if not isinstance(private_key, RSAPrivateKey) or private_key.key_size < 2048:
            raise RecoveryVerificationError(
                f"Signing key {key.key_id} is not a supported RSA private key."
            )
        if _public_jwk_for_private_key(private_key, key.key_id) != key.public_jwk:
            raise RecoveryVerificationError(
                f"Signing key {key.key_id} does not match its stored public JWK."
            )

    try:
        public_jwks = get_published_public_jwks(now=now)
    except Exception as exc:
        raise RecoveryVerificationError(
            "Published public-JWKS projection could not be validated."
        ) from exc
    public_jwks_digest = hashlib.sha256(
        json.dumps(public_jwks, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()

    return {
        "key_count": len(keys),
        "root_key_versions": sorted(root_versions),
        "envelope_versions": sorted(envelope_versions),
        "active_key_ids": sorted(
            key.key_id for key in keys if key.status == SigningKey.Status.ACTIVE
        ),
        "public_jwks_sha256": public_jwks_digest,
    }


def create_backup_manifest(
    *,
    backup_id: str,
    backup_file: str | Path,
    application_release: str,
) -> dict:
    """Create a manifest from a restored backup database after verifying every key."""
    if not isinstance(backup_id, str) or not _BACKUP_ID.fullmatch(backup_id):
        raise RecoveryVerificationError("A valid backup identifier is required.")
    if not isinstance(application_release, str) or not application_release.strip():
        raise RecoveryVerificationError("An application release identifier is required.")
    artifact = _hash_artifact(backup_file)
    manifest_time = timezone.now()
    inventory = _verified_inventory(now=manifest_time)
    created_at = manifest_time.astimezone(datetime_timezone.utc).isoformat()

    return {
        "manifest_schema_version": _MANIFEST_SCHEMA_VERSION,
        "backup_id": backup_id,
        "created_at": created_at,
        "artifact": artifact,
        "application_release": application_release.strip(),
        "schema_identifier": _schema_identifier(),
        "signing_keys": inventory,
    }


def verify_backup_recovery(
    *,
    manifest: dict,
    backup_file: str | Path,
    application_release: str,
) -> dict:
    """Verify artifact identity and all signing-key material on an isolated restore."""
    expected_top_level = {
        "manifest_schema_version",
        "backup_id",
        "created_at",
        "artifact",
        "application_release",
        "schema_identifier",
        "signing_keys",
    }
    if not isinstance(manifest, dict) or set(manifest) != expected_top_level:
        raise RecoveryVerificationError("Recovery manifest has an invalid structure.")
    if (
        isinstance(manifest["manifest_schema_version"], bool)
        or manifest["manifest_schema_version"] != _MANIFEST_SCHEMA_VERSION
    ):
        raise RecoveryVerificationError("Unsupported recovery manifest schema version.")
    if not isinstance(manifest["backup_id"], str) or not _BACKUP_ID.fullmatch(manifest["backup_id"]):
        raise RecoveryVerificationError("Recovery manifest backup identifier is invalid.")
    if (
        not isinstance(application_release, str)
        or not application_release.strip()
        or not isinstance(manifest["application_release"], str)
        or manifest["application_release"] != application_release
    ):
        raise RecoveryVerificationError("Application release does not match the recovery manifest.")
    if (
        not isinstance(manifest["schema_identifier"], str)
        or manifest["schema_identifier"] != _schema_identifier()
    ):
        raise RecoveryVerificationError("Restored Django migration state does not match the recovery manifest.")
    try:
        created_at = datetime.fromisoformat(manifest["created_at"])
    except (TypeError, ValueError) as exc:
        raise RecoveryVerificationError("Recovery manifest creation timestamp is invalid.") from exc
    if created_at.tzinfo is None or created_at.utcoffset() is None:
        raise RecoveryVerificationError("Recovery manifest timestamp must include a timezone.")

    expected_artifact = manifest["artifact"]
    if (
        not isinstance(expected_artifact, dict)
        or set(expected_artifact) != {"sha256", "size_bytes"}
        or not isinstance(expected_artifact.get("sha256"), str)
        or not _SHA256.fullmatch(expected_artifact["sha256"])
        or isinstance(expected_artifact.get("size_bytes"), bool)
        or not isinstance(expected_artifact.get("size_bytes"), int)
        or expected_artifact["size_bytes"] <= 0
    ):
        raise RecoveryVerificationError("Recovery manifest artifact metadata is invalid.")
    actual_artifact = _hash_artifact(backup_file)
    if actual_artifact != expected_artifact:
        raise RecoveryVerificationError("Backup artifact digest or size does not match the manifest.")

    actual_inventory = _verified_inventory(now=created_at)
    if manifest["signing_keys"] != actual_inventory:
        raise RecoveryVerificationError(
            "Restored signing-key inventory does not match the recovery manifest."
        )

    return {
        "verified": True,
        "backup_id": manifest["backup_id"],
        "key_count": actual_inventory["key_count"],
        "root_key_versions": actual_inventory["root_key_versions"],
        "envelope_versions": actual_inventory["envelope_versions"],
        "active_key_ids": actual_inventory["active_key_ids"],
        "private_material_exported": False,
        "root_key_material_exported": False,
    }
