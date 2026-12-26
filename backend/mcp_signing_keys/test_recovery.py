import base64
import json
from pathlib import Path
import tempfile
from datetime import timedelta
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.db import connection
from django.test import TestCase, override_settings, skipUnlessDBFeature
from django.utils import timezone

from .models import SigningKey
from .recovery import (
    RecoveryVerificationError,
    create_backup_manifest,
    verify_backup_recovery,
)
from .services import activate_signing_key, stage_signing_key


def _recovery_keypair(key_id):
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import rsa

    private = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pem = private.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    )
    numbers = private.public_key().public_numbers()

    def encode(number):
        return base64.urlsafe_b64encode(
            number.to_bytes((number.bit_length() + 7) // 8, "big")
        ).rstrip(b"=").decode("ascii")

    jwk = {
        "kty": "RSA",
        "use": "sig",
        "alg": "RS256",
        "kid": key_id,
        "n": encode(numbers.n),
        "e": encode(numbers.e),
    }
    return pem, jwk


@override_settings(
    MCP_SIGNING_KEYS_ROOT_KEY=base64.b64encode(b"r" * 32).decode("ascii"),
    MCP_SIGNING_KEYS_ROOT_KEYRING_JSON="",
    MCP_SIGNING_KEYS_ACTIVE_ROOT_KEY_VERSION="",
)
class SigningKeyRecoveryTests(TestCase):
    def setUp(self):
        if connection.vendor != "postgresql":
            self.skipTest("Signing-key recovery verification requires PostgreSQL.")
        self.operator = get_user_model().objects.create_user(
            email="recovery-operator@example.test",
            password="unused",
            name="Recovery Operator",
        )
        permission = Permission.objects.get(
            codename="manage_signing_keys",
            content_type__app_label="mcp_signing_keys",
        )
        self.operator.user_permissions.add(permission)
        self.backup = tempfile.TemporaryDirectory()
        self.addCleanup(self.backup.cleanup)
        self.backup_file = Path(self.backup.name) / "database.dump"
        self.backup_file.write_bytes(b"synthetic backup artifact for isolated tests")

    def _create_inventory(self):
        active_pem, active_jwk = _recovery_keypair("recovery-active")
        active = stage_signing_key(
            actor=self.operator,
            key_id="recovery-active",
            public_jwk=active_jwk,
            private_key_pem=active_pem,
        )
        activate_signing_key(actor=self.operator, key_id=active.key_id)

        staged_pem, staged_jwk = _recovery_keypair("recovery-staged")
        stage_signing_key(
            actor=self.operator,
            key_id="recovery-staged",
            public_jwk=staged_jwk,
            private_key_pem=staged_pem,
        )
        return active_pem, active, staged_pem

    @skipUnlessDBFeature("supports_transactions")
    def test_manifest_verifies_artifact_and_every_signing_key_without_exporting_secrets(self):
        active_pem, active, staged_pem = self._create_inventory()
        manifest = create_backup_manifest(
            backup_id="restore-drill-2026-12-25",
            backup_file=self.backup_file,
            application_release="release-test-1",
        )

        self.assertEqual(manifest["signing_keys"]["key_count"], 2)
        self.assertEqual(manifest["signing_keys"]["root_key_versions"], [1])
        self.assertEqual(manifest["signing_keys"]["envelope_versions"], [1])
        self.assertEqual(manifest["signing_keys"]["active_key_ids"], [active.key_id])

        serialized = json.dumps(manifest)
        self.assertNotIn(active_pem.decode("utf-8"), serialized)
        self.assertNotIn(staged_pem.decode("utf-8"), serialized)
        self.assertNotIn(base64.b64encode(b"r" * 32).decode("ascii"), serialized)
        for key in SigningKey.objects.all():
            self.assertNotIn(key.encrypted_private_key, serialized)

        report = verify_backup_recovery(
            manifest=manifest,
            backup_file=self.backup_file,
            application_release="release-test-1",
        )
        self.assertTrue(report["verified"])
        self.assertEqual(report["key_count"], 2)
        self.assertFalse(report["private_material_exported"])
        self.assertFalse(report["root_key_material_exported"])

    def test_changed_backup_artifact_fails_verification(self):
        self._create_inventory()
        manifest = create_backup_manifest(
            backup_id="artifact-tamper",
            backup_file=self.backup_file,
            application_release="release-test-1",
        )
        self.backup_file.write_bytes(b"changed artifact")
        with self.assertRaises(RecoveryVerificationError):
            verify_backup_recovery(
                manifest=manifest,
                backup_file=self.backup_file,
                application_release="release-test-1",
            )

    def test_release_or_schema_mismatch_fails_verification(self):
        self._create_inventory()
        manifest = create_backup_manifest(
            backup_id="compatibility-check",
            backup_file=self.backup_file,
            application_release="release-test-1",
        )
        with self.assertRaises(RecoveryVerificationError):
            verify_backup_recovery(
                manifest=manifest,
                backup_file=self.backup_file,
                application_release="release-test-2",
            )
        manifest["schema_identifier"] = "django-migrations-sha256:" + ("0" * 64)
        with self.assertRaises(RecoveryVerificationError):
            verify_backup_recovery(
                manifest=manifest,
                backup_file=self.backup_file,
                application_release="release-test-1",
            )

    def test_missing_referenced_root_key_version_fails_closed(self):
        self._create_inventory()
        manifest = create_backup_manifest(
            backup_id="missing-root-version",
            backup_file=self.backup_file,
            application_release="release-test-1",
        )
        encoded = base64.b64encode(b"x" * 32).decode("ascii")
        with override_settings(
            MCP_SIGNING_KEYS_ROOT_KEY="",
            MCP_SIGNING_KEYS_ROOT_KEYRING_JSON='{"2":"' + encoded + '"}',
            MCP_SIGNING_KEYS_ACTIVE_ROOT_KEY_VERSION="2",
        ):
            with self.assertRaises(RecoveryVerificationError):
                verify_backup_recovery(
                    manifest=manifest,
                    backup_file=self.backup_file,
                    application_release="release-test-1",
                )

    def test_inventory_drift_after_manifest_creation_fails_verification(self):
        self._create_inventory()
        manifest = create_backup_manifest(
            backup_id="inventory-drift",
            backup_file=self.backup_file,
            application_release="release-test-1",
        )
        extra_pem, extra_jwk = _recovery_keypair("added-after-manifest")
        stage_signing_key(
            actor=self.operator,
            key_id="added-after-manifest",
            public_jwk=extra_jwk,
            private_key_pem=extra_pem,
        )
        with self.assertRaises(RecoveryVerificationError):
            verify_backup_recovery(
                manifest=manifest,
                backup_file=self.backup_file,
                application_release="release-test-1",
            )

    def test_public_jwks_snapshot_is_stable_after_verify_only_overlap_expires(self):
        _, active, _ = self._create_inventory()
        next_pem, next_jwk = _recovery_keypair("recovery-next")
        next_key = stage_signing_key(
            actor=self.operator,
            key_id="recovery-next",
            public_jwk=next_jwk,
            private_key_pem=next_pem,
        )
        rotation_time = timezone.now()
        activate_signing_key(actor=self.operator, key_id=next_key.key_id, now=rotation_time)
        manifest_time = rotation_time + timedelta(minutes=5)
        with patch("mcp_signing_keys.recovery.timezone.now", return_value=manifest_time):
            manifest = create_backup_manifest(
                backup_id="jwks-time-snapshot",
                backup_file=self.backup_file,
                application_release="release-test-1",
            )
        # Verification may happen after the previous key's verify-only window has
        # expired. It must compare the public projection at manifest time.
        with patch("mcp_signing_keys.recovery.timezone.now", return_value=manifest_time + timedelta(minutes=60)):
            report = verify_backup_recovery(
                manifest=manifest,
                backup_file=self.backup_file,
                application_release="release-test-1",
            )
        self.assertTrue(report["verified"])
        self.assertEqual(report["active_key_ids"], [next_key.key_id])

    def test_manifest_rejects_unexpected_or_secret_fields(self):
        self._create_inventory()
        manifest = create_backup_manifest(
            backup_id="strict-schema",
            backup_file=self.backup_file,
            application_release="release-test-1",
        )
        manifest["root_key_bytes"] = base64.b64encode(b"r" * 32).decode("ascii")
        with self.assertRaises(RecoveryVerificationError):
            verify_backup_recovery(
                manifest=manifest,
                backup_file=self.backup_file,
                application_release="release-test-1",
            )
