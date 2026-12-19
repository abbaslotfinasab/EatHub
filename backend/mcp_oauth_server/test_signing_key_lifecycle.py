"""PostgreSQL-backed lifecycle tests for EatHub-owned OAuth signing keys."""
from datetime import timedelta
import base64
from unittest import skipUnless

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.core.exceptions import PermissionDenied, ValidationError
from django.test import TestCase, override_settings
from django.utils import timezone


@skipUnless("oauth2_provider" in settings.INSTALLED_APPS, "Requires isolated OAuth provider settings.")
class OAuthSigningKeyLifecycleTests(TestCase):
    def setUp(self):
        self._root_key_override = override_settings(MCP_OAUTH_SIGNING_ENCRYPTION_KEY=base64.b64encode(b"x" * 32).decode("ascii"))
        self._root_key_override.enable()
        self.addCleanup(self._root_key_override.disable)

    @classmethod
    def setUpTestData(cls):
        user_model = get_user_model()
        cls.operator = user_model.objects.create_user(
            email="signing-operator@example.test",
            password="test-password",
            name="Signing Operator",
            number="sign-op-3001",
        )
        cls.operator.is_staff = True
        cls.operator.save(update_fields=["is_staff"])
        cls.operator.user_permissions.add(
            Permission.objects.get(content_type__app_label="mcp_oauth_server", codename="manage_oauth_clients")
        )
        cls.operator.user_permissions.add(
            Permission.objects.get(content_type__app_label="mcp_oauth_server", codename="manage_oauth_signing_keys")
        )
        cls.outsider = user_model.objects.create_user(
            email="signing-outsider@example.test",
            password="test-password",
            name="Signing Outsider",
            number="sign-out-3002",
        )
        cls.staff_without_permission = user_model.objects.create_user(
            email="signing-staff-no-perm@example.test",
            password="test-password",
            name="Staff Without Lifecycle Permission",
            number="sign-staff-3004",
        )
        cls.staff_without_permission.is_staff = True
        cls.staff_without_permission.save(update_fields=["is_staff"])

    def make_key(self, key_id):
        from mcp_oauth_server.signing import load_active_signing_key

        private = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        pem = private.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
        key = load_active_signing_key(private_key_pem=pem, key_id=key_id)
        return key, pem

    def stage(self, key_id):
        from mcp_oauth_server.signing_key_lifecycle import stage_signing_key

        key, pem = self.make_key(key_id)
        row = stage_signing_key(
            actor=self.operator,
            key_id=key_id,
            public_jwk=key.public_jwk,
            private_key_pem=pem,
        )
        return row, pem

    def test_stage_persists_public_metadata_and_encrypted_private_key_only(self):
        from mcp_oauth_server.models import OAuthSigningKey, OAuthSigningKeyAuditEvent

        row, pem = self.stage("stage-key-1")
        self.assertEqual(row.status, OAuthSigningKey.Status.STAGED)
        self.assertEqual(row.public_jwk["kid"], row.key_id)
        self.assertEqual(set(row.public_jwk), {"kty", "use", "alg", "kid", "n", "e"})
        self.assertTrue(row.encrypted_private_key.startswith("v2:"))
        self.assertNotIn(pem.decode("utf-8"), row.encrypted_private_key)
        self.assertEqual(row.encryption_key_version, 2)
        self.assertEqual(row.root_key_version, 1)
        self.assertEqual(OAuthSigningKeyAuditEvent.objects.get(key=row).action, "staged")
        self.assertNotIn("secret_reference", {field.name for field in OAuthSigningKey._meta.fields})
        self.assertNotIn("private_key_pem", {field.name for field in OAuthSigningKey._meta.fields})

    def test_only_explicitly_authorized_operator_can_stage_or_activate_keys(self):
        from mcp_oauth_server.signing_key_lifecycle import (
            OAuthSigningKeyLifecycleError, activate_signing_key, stage_signing_key,
        )

        key, pem = self.make_key("forbidden-key")
        with self.assertRaises(PermissionDenied):
            stage_signing_key(
                actor=self.outsider, key_id=key.key_id, public_jwk=key.public_jwk,
                private_key_pem=pem,
            )
        row, _ = self.stage("staff-only-key")
        with self.assertRaises(PermissionDenied):
            activate_signing_key(
                actor=self.staff_without_permission, key_id=row.key_id,
            )
        with self.assertRaises(PermissionDenied):
            activate_signing_key(
                actor=self.outsider, key_id=row.key_id,
                )

    def test_activation_rejects_tampered_persisted_ciphertext(self):
        from mcp_oauth_server.signing_key_lifecycle import (
            OAuthSigningKeyLifecycleError, activate_signing_key,
        )

        row, _ = self.stage("tampered-key")
        encoded = row.encrypted_private_key[3:]
        encoded = ("A" if encoded[0] != "A" else "B") + encoded[1:]
        row.encrypted_private_key = "v1:" + encoded
        # Simulate storage corruption, bypassing the model's immutability guard.
        type(row).objects.filter(pk=row.pk).update(encrypted_private_key=row.encrypted_private_key)
        with self.assertRaises(OAuthSigningKeyLifecycleError):
            activate_signing_key(actor=self.operator, key_id=row.key_id)
        row.refresh_from_db()
        self.assertEqual(row.status, row.Status.STAGED)

    def test_rotation_publishes_new_key_and_keeps_old_key_verify_only(self):
        from mcp_oauth_server.signing_key_lifecycle import (
            activate_signing_key, get_published_public_jwks,
        )

        first, first_pem = self.stage("rotation-key-1")
        now = timezone.now()
        activate_signing_key(
            actor=self.operator, key_id=first.key_id,
            now=now,
        )
        second, second_pem = self.stage("rotation-key-2")
        activate_signing_key(
            actor=self.operator, key_id=second.key_id,
            now=now + timedelta(seconds=1),
        )
        first.refresh_from_db()
        second.refresh_from_db()
        self.assertEqual(first.status, first.Status.VERIFY_ONLY)
        self.assertEqual(first.verify_until, now + timedelta(seconds=1, minutes=30))
        self.assertEqual(second.status, second.Status.ACTIVE)
        self.assertEqual(
            {item["kid"] for item in get_published_public_jwks()["keys"]},
            {"rotation-key-1", "rotation-key-2"},
        )
        self.assertEqual(first.audit_events.get(action="moved_to_verify_only").details["overlap_seconds"], 1800)

    def test_verify_only_key_cannot_retire_before_overlap_but_can_after(self):
        from mcp_oauth_server.signing_key_lifecycle import (
            OAuthSigningKeyLifecycleError, activate_signing_key,
            retire_verify_only_signing_key,
        )

        first, first_pem = self.stage("retire-key-1")
        start = timezone.now()
        activate_signing_key(
            actor=self.operator, key_id=first.key_id,
            now=start,
        )
        second, second_pem = self.stage("retire-key-2")
        activate_signing_key(
            actor=self.operator, key_id=second.key_id,
            now=start + timedelta(seconds=1),
        )
        with self.assertRaises(OAuthSigningKeyLifecycleError):
            retire_verify_only_signing_key(
                actor=self.operator, key_id=first.key_id, now=start + timedelta(minutes=10),
            )
        retired = retire_verify_only_signing_key(
            actor=self.operator, key_id=first.key_id, now=start + timedelta(minutes=31),
        )
        self.assertEqual(retired.status, retired.Status.RETIRED)
        self.assertIsNotNone(retired.retired_at)

    def test_emergency_revocation_immediately_removes_key_from_jwks(self):
        from mcp_oauth_server.signing_key_lifecycle import (
            activate_signing_key, emergency_revoke_signing_key, get_published_public_jwks,
        )

        row, pem = self.stage("compromised-key")
        activate_signing_key(
            actor=self.operator, key_id=row.key_id,
        )
        revoked = emergency_revoke_signing_key(
            actor=self.operator, key_id=row.key_id, reason="Suspected private-key compromise",
        )
        self.assertEqual(revoked.status, revoked.Status.REVOKED)
        self.assertIsNotNone(revoked.revoked_at)
        self.assertEqual(revoked.encrypted_private_key, "")
        self.assertTrue(revoked.audit_events.get(action="emergency_revoked").details["private_material_destroyed"])
        self.assertEqual(get_published_public_jwks(), {"keys": []})
        self.assertEqual(revoked.audit_events.get(action="emergency_revoked").details["reason"],
                         "Suspected private-key compromise")

    def test_ciphertext_authentication_rejects_tampering_and_wrong_root_key(self):
        from django.test import override_settings
        from mcp_oauth_server.signing_key_encryption import SigningKeyEncryptionError, decrypt_private_key
        row, pem = self.stage("encrypted-integrity-key")
        self.assertEqual(decrypt_private_key(encrypted_private_key=row.encrypted_private_key, key_id=row.key_id, algorithm=row.algorithm, version=row.encryption_key_version), pem)
        damaged = row.encrypted_private_key[:3] + ("A" if row.encrypted_private_key[3] != "A" else "B")
        with self.assertRaises(SigningKeyEncryptionError):
            decrypt_private_key(encrypted_private_key=damaged, key_id=row.key_id, algorithm=row.algorithm, version=row.encryption_key_version)
        with override_settings(MCP_OAUTH_SIGNING_ENCRYPTION_KEY=base64.b64encode(b"y" * 32).decode("ascii")):
            with self.assertRaises(SigningKeyEncryptionError):
                decrypt_private_key(encrypted_private_key=row.encrypted_private_key, key_id=row.key_id, algorithm=row.algorithm, version=row.encryption_key_version)

    def test_ciphertext_envelope_rejects_noncanonical_base64url(self):
        from mcp_oauth_server.signing_key_encryption import SigningKeyEncryptionError, decrypt_private_key

        row, _ = self.stage("noncanonical-envelope-key")
        encoded = row.encrypted_private_key[3:]
        malformed = row.encrypted_private_key[:3] + "!" + encoded
        with self.assertRaises(SigningKeyEncryptionError):
            decrypt_private_key(
                encrypted_private_key=malformed,
                key_id=row.key_id,
                algorithm=row.algorithm,
                version=row.encryption_key_version,
            )

    def test_public_jwk_rejects_private_material_and_weak_rsa_keys(self):
        from mcp_oauth_server.signing_key_lifecycle import (
            OAuthSigningKeyLifecycleError, validate_public_jwk,
        )

        key, _ = self.make_key("strict-jwk")
        with self.assertRaises(OAuthSigningKeyLifecycleError):
            validate_public_jwk(key_id=key.key_id, public_jwk={**key.public_jwk, "d": "private"})
        weak = rsa.generate_private_key(public_exponent=65537, key_size=1024)
        weak_pem = weak.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
        from mcp_oauth_server.signing import load_active_signing_key
        numbers = weak.public_key().public_numbers()
        def encode_uint(value):
            raw = value.to_bytes((value.bit_length() + 7) // 8, "big")
            return __import__("base64").urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")
        weak_jwk = {
            "kty": "RSA", "use": "sig", "alg": "RS256", "kid": "weak-jwk",
            "n": encode_uint(numbers.n), "e": encode_uint(numbers.e),
        }
        with self.assertRaises(OAuthSigningKeyLifecycleError):
            validate_public_jwk(key_id="weak-jwk", public_jwk=weak_jwk)


    def test_member_token_uses_active_registry_key_and_registry_jwks_view(self):
        from types import SimpleNamespace
        from django.test import RequestFactory, override_settings
        from mcp_oauth_server.client_lifecycle import activate_client, provision_public_client
        from mcp_oauth_server.signing_key_lifecycle import (
            activate_signing_key, get_published_public_jwks, stage_signing_key,
        )
        from mcp_oauth_server.views import create_registry_jwks_view
        from mcp_oauth_spike.jwt_issuer import issue_member_access_token
        import jwt

        owner = get_user_model().objects.create_user(
            email="signing-owner@example.test",
            password="test-password",
            name="Signing Owner",
            number="sign-own-3003",
        )
        client = provision_public_client(
            actor=self.operator,
            owner=owner,
            display_name="Managed Signing Test Client",
            environment="development",
            redirect_uris=["https://client.example.test/managed-callback"],
            resource_audiences=["https://mcp.eathub.example"],
            allowed_scopes=["eathub:mcp:read"],
        )
        activate_client(actor=self.operator, client_id=client.client_id)
        key, pem = self.make_key("managed-issuer-key")
        stage_signing_key(
            actor=self.operator,
            key_id=key.key_id,
            public_jwk=key.public_jwk,
            private_key_pem=pem,
        )
        activate_signing_key(
            actor=self.operator,
            key_id=key.key_id,
        )
        request = SimpleNamespace(
            user=owner, client=client.dot_application, resource="https://mcp.eathub.example",
        )
        with override_settings(
            MCP_OAUTH_JWT_ISSUER="https://auth.eathub.example/oauth",
            MCP_OAUTH_JWT_RESOURCE_AUDIENCE="https://mcp.eathub.example",
            MCP_OAUTH_JWT_PRIVATE_KEY="",
            MCP_OAUTH_JWT_KEY_ID="",
            MCP_OAUTH_JWT_ALGORITHM="RS256",
        ):
            token = issue_member_access_token(
                {"expires_in": 300, "scope": "eathub:mcp:read"}, request,
            )
            self.assertEqual(jwt.get_unverified_header(token)["kid"], "managed-issuer-key")
            jwks_view = create_registry_jwks_view(get_published_public_jwks)
            response = jwks_view(RequestFactory().get("/.well-known/jwks.json"))
            self.assertEqual(response.status_code, 200)
            self.assertEqual(
                [entry["kid"] for entry in __import__("json").loads(response.content)["keys"]],
                ["managed-issuer-key"],
            )



    def test_legacy_v1_ciphertext_remains_readable_after_root_key_versioning(self):
        import os
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM
        from mcp_oauth_server.signing_key_encryption import decrypt_private_key

        row, pem = self.stage("legacy-v1-compatibility")
        nonce = os.urandom(12)
        aad = f"eathub:mcp-oauth-signing-key:1:RS256:{row.key_id}".encode("utf-8")
        legacy_ciphertext = AESGCM(b"x" * 32).encrypt(nonce, pem, aad)
        envelope = "v1:" + base64.urlsafe_b64encode(
            nonce + legacy_ciphertext
        ).rstrip(b"=").decode("ascii")
        self.assertEqual(
            decrypt_private_key(
                encrypted_private_key=envelope,
                key_id=row.key_id,
                algorithm="RS256",
                version=1,
                root_key_version=1,
            ),
            pem,
        )

    def test_root_key_version_is_immutable_through_ordinary_model_save(self):
        row, _ = self.stage("immutable-root-version")
        row.root_key_version = 2
        with self.assertRaises(ValidationError):
            row.save()

    def test_root_key_reencryption_is_atomic_and_audited(self):
        from django.db import connection
        from django.test import override_settings
        from mcp_oauth_server.models import (
            OAuthSigningKeyAuditEvent, OAuthSigningKeyRotationAuditEvent,
        )
        from mcp_oauth_server.signing_key_encryption import (
            SigningKeyEncryptionError, decrypt_private_key,
        )
        from mcp_oauth_server.signing_key_lifecycle import (
            reencrypt_signing_keys_for_root_rotation,
        )

        if connection.vendor != "postgresql":
            self.skipTest("Root-key rotation requires PostgreSQL advisory locks.")
        first, first_pem = self.stage("root-rotation-first")
        second, second_pem = self.stage("root-rotation-second")
        keyring = {
            1: base64.b64encode(b"x" * 32).decode("ascii"),
            2: base64.b64encode(b"z" * 32).decode("ascii"),
        }
        with override_settings(
            MCP_OAUTH_SIGNING_ENCRYPTION_KEYS=keyring,
            MCP_OAUTH_SIGNING_ENCRYPTION_ACTIVE_VERSION=2,
        ):
            result = reencrypt_signing_keys_for_root_rotation(
                actor=self.operator, source_root_key_version=1, target_root_key_version=2,
            )
            self.assertEqual(result["changed_key_count"], 2)
            first.refresh_from_db()
            second.refresh_from_db()
            self.assertEqual(first.root_key_version, 2)
            self.assertEqual(second.root_key_version, 2)
            for row, expected_pem in ((first, first_pem), (second, second_pem)):
                self.assertEqual(
                    decrypt_private_key(
                        encrypted_private_key=row.encrypted_private_key,
                        key_id=row.key_id,
                        algorithm=row.algorithm,
                        version=row.encryption_key_version,
                        root_key_version=2,
                    ),
                    expected_pem,
                )
                with self.assertRaises(SigningKeyEncryptionError):
                    decrypt_private_key(
                        encrypted_private_key=row.encrypted_private_key,
                        key_id=row.key_id,
                        algorithm=row.algorithm,
                        version=row.encryption_key_version,
                        root_key_version=1,
                    )
            self.assertEqual(
                OAuthSigningKeyRotationAuditEvent.objects.filter(
                    source_root_key_version=1, target_root_key_version=2,
                    changed_key_count=2,
                ).count(),
                1,
            )
            for row in (first, second):
                event = OAuthSigningKeyAuditEvent.objects.get(
                    key=row, action="root_key_reencrypted",
                )
                self.assertEqual(event.details["source_root_key_version"], 1)
                self.assertEqual(event.details["target_root_key_version"], 2)
                self.assertNotIn("encrypted_private_key", str(event.details).lower())
                self.assertNotIn("private", str(event.details).lower())

            with override_settings(MCP_OAUTH_SIGNING_ENCRYPTION_ACTIVE_VERSION=1):
                rollback_result = reencrypt_signing_keys_for_root_rotation(
                    actor=self.operator, source_root_key_version=2, target_root_key_version=1,
                )
                self.assertEqual(rollback_result["changed_key_count"], 2)
                first.refresh_from_db()
                second.refresh_from_db()
                self.assertEqual(first.root_key_version, 1)
                self.assertEqual(second.root_key_version, 1)
                self.assertEqual(
                    decrypt_private_key(
                        encrypted_private_key=first.encrypted_private_key,
                        key_id=first.key_id,
                        algorithm=first.algorithm,
                        version=first.encryption_key_version,
                        root_key_version=1,
                    ),
                    first_pem,
                )

    def test_root_key_reencryption_rolls_back_all_rows_on_corrupt_ciphertext(self):
        from django.db import connection
        from django.test import override_settings
        from mcp_oauth_server.models import (
            OAuthSigningKey, OAuthSigningKeyAuditEvent, OAuthSigningKeyRotationAuditEvent,
        )
        from mcp_oauth_server.signing_key_lifecycle import (
            OAuthSigningKeyLifecycleError, reencrypt_signing_keys_for_root_rotation,
        )

        if connection.vendor != "postgresql":
            self.skipTest("Root-key rotation requires PostgreSQL advisory locks.")
        first, _ = self.stage("root-rollback-first")
        second, _ = self.stage("root-rollback-second")
        damaged = second.encrypted_private_key[:3] + (
            "A" if second.encrypted_private_key[3] != "A" else "B"
        ) + second.encrypted_private_key[4:]
        OAuthSigningKey.objects.filter(pk=second.pk).update(encrypted_private_key=damaged)
        keyring = {
            1: base64.b64encode(b"x" * 32).decode("ascii"),
            2: base64.b64encode(b"z" * 32).decode("ascii"),
        }
        with override_settings(
            MCP_OAUTH_SIGNING_ENCRYPTION_KEYS=keyring,
            MCP_OAUTH_SIGNING_ENCRYPTION_ACTIVE_VERSION=2,
        ):
            with self.assertRaises(OAuthSigningKeyLifecycleError):
                reencrypt_signing_keys_for_root_rotation(
                    actor=self.operator, source_root_key_version=1, target_root_key_version=2,
                )
        first.refresh_from_db()
        second.refresh_from_db()
        self.assertEqual(first.root_key_version, 1)
        self.assertEqual(second.root_key_version, 1)
        self.assertEqual(
            OAuthSigningKeyAuditEvent.objects.filter(action="root_key_reencrypted").count(), 0,
        )
        self.assertEqual(OAuthSigningKeyRotationAuditEvent.objects.count(), 0)


    def test_read_only_ring_verification_reports_only_aggregate_metadata(self):
        from django.db import connection
        from django.test import override_settings
        from mcp_oauth_server.models import OAuthSigningKey
        from mcp_oauth_server.signing_key_lifecycle import emergency_revoke_signing_key
        from mcp_oauth_server.signing_key_verification import verify_signing_key_ring

        if connection.vendor != "postgresql":
            self.skipTest("Signing-key ring verification requires PostgreSQL advisory locks.")
        retained, _ = self.stage("verify-retained-key")
        revoked, _ = self.stage("verify-revoked-key")
        from mcp_oauth_server.signing_key_lifecycle import activate_signing_key
        activate_signing_key(actor=self.operator, key_id=revoked.key_id)
        emergency_revoke_signing_key(
            actor=self.operator, key_id=revoked.key_id, reason="verification tombstone test",
        )
        with override_settings(
            MCP_OAUTH_SIGNING_ENCRYPTION_KEYS={
                1: base64.b64encode(b"x" * 32).decode("ascii"),
            },
            MCP_OAUTH_SIGNING_ENCRYPTION_ACTIVE_VERSION=1,
        ):
            result = verify_signing_key_ring(actor=self.operator)
        self.assertEqual(result["verified_retained_rows"], 1)
        self.assertEqual(result["empty_revoked_tombstones"], 1)
        self.assertEqual(result["root_key_version_counts"], {1: 1})
        self.assertEqual(result["status_counts"][OAuthSigningKey.Status.STAGED], 1)
        self.assertEqual(result["status_counts"][OAuthSigningKey.Status.REVOKED], 1)
        self.assertNotIn(retained.key_id, str(result))
        self.assertNotIn("encrypted_private_key", str(result))

    def test_read_only_ring_verification_requires_signing_key_operator_permission(self):
        from django.db import connection
        from django.core.exceptions import PermissionDenied
        from mcp_oauth_server.signing_key_verification import verify_signing_key_ring

        if connection.vendor != "postgresql":
            self.skipTest("Signing-key ring verification requires PostgreSQL advisory locks.")
        with self.assertRaises(PermissionDenied):
            verify_signing_key_ring(actor=self.staff_without_permission)

    def test_read_only_ring_verification_fails_closed_for_corrupt_ciphertext(self):
        from django.db import connection
        from mcp_oauth_server.models import OAuthSigningKey
        from mcp_oauth_server.signing_key_lifecycle import OAuthSigningKeyLifecycleError
        from mcp_oauth_server.signing_key_verification import verify_signing_key_ring

        if connection.vendor != "postgresql":
            self.skipTest("Signing-key ring verification requires PostgreSQL advisory locks.")
        row, _ = self.stage("verify-corrupt-key")
        damaged = row.encrypted_private_key[:3] + (
            "A" if row.encrypted_private_key[3] != "A" else "B"
        ) + row.encrypted_private_key[4:]
        OAuthSigningKey.objects.filter(pk=row.pk).update(encrypted_private_key=damaged)
        with self.assertRaises(OAuthSigningKeyLifecycleError):
            verify_signing_key_ring(actor=self.operator)

    def test_read_only_ring_verification_rejects_missing_root_key_version(self):
        from django.db import connection
        from django.test import override_settings
        from mcp_oauth_server.signing_key_lifecycle import OAuthSigningKeyLifecycleError
        from mcp_oauth_server.signing_key_verification import verify_signing_key_ring

        if connection.vendor != "postgresql":
            self.skipTest("Signing-key ring verification requires PostgreSQL advisory locks.")
        self.stage("verify-missing-root-key")
        with override_settings(MCP_OAUTH_SIGNING_ENCRYPTION_KEYS={
            2: base64.b64encode(b"z" * 32).decode("ascii"),
        }):
            with self.assertRaises(OAuthSigningKeyLifecycleError):
                verify_signing_key_ring(actor=self.operator)

    def test_read_only_ring_verification_rejects_public_private_mismatch(self):
        from django.db import connection
        from mcp_oauth_server.models import OAuthSigningKey
        from mcp_oauth_server.signing_key_lifecycle import OAuthSigningKeyLifecycleError
        from mcp_oauth_server.signing_key_verification import verify_signing_key_ring

        if connection.vendor != "postgresql":
            self.skipTest("Signing-key ring verification requires PostgreSQL advisory locks.")
        row, _ = self.stage("verify-jwk-mismatch")
        other_key, _ = self.make_key(row.key_id)
        OAuthSigningKey.objects.filter(pk=row.pk).update(public_jwk=other_key.public_jwk)
        with self.assertRaises(OAuthSigningKeyLifecycleError):
            verify_signing_key_ring(actor=self.operator)

    def test_read_only_ring_verification_fails_closed_on_non_postgresql(self):
        from unittest.mock import patch
        from mcp_oauth_server.signing_key_lifecycle import OAuthSigningKeyLifecycleError
        from mcp_oauth_server.signing_key_verification import verify_signing_key_ring

        with patch("mcp_oauth_server.signing_key_verification.connection.vendor", "sqlite"):
            with self.assertRaises(OAuthSigningKeyLifecycleError):
                verify_signing_key_ring(actor=self.operator)
