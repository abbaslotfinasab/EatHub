"""PostgreSQL race coverage for managed signing-key rotation and token issuance."""
from concurrent.futures import ThreadPoolExecutor
import base64
from threading import Event
from time import sleep
from unittest import skipUnless
from unittest.mock import patch

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.db import close_old_connections, connection, transaction
from django.test import TransactionTestCase, override_settings

from unittest import skipUnless as skip_unless


@override_settings(MCP_OAUTH_SIGNING_ENCRYPTION_KEY=base64.b64encode(b"r" * 32).decode("ascii"))
@skipUnless(
    "oauth2_provider" in settings.INSTALLED_APPS and connection.vendor == "postgresql",
    "Requires isolated OAuth settings and PostgreSQL row-level locks.",
)
class SigningRotationIssuancePostgreSQLRaceTests(TransactionTestCase):
    reset_sequences = True

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.old_pem = cls._make_private_key()
        cls.new_pem = cls._make_private_key()

    @staticmethod
    def _make_private_key():
        private = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        return private.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )

    def setUp(self):
        from mcp_oauth_server.client_lifecycle import activate_client, provision_public_client
        from mcp_oauth_server.signing import load_active_signing_key
        from mcp_oauth_server.signing_key_lifecycle import activate_signing_key, stage_signing_key

        user_model = get_user_model()
        self.operator = user_model.objects.create_user(
            email="rotation-race-operator@example.test",
            password="test-password",
            name="Rotation Race Operator",
            number="rot-race-op-1",
        )
        self.operator.is_staff = True
        self.operator.save(update_fields=["is_staff"])
        self.operator.user_permissions.add(
            Permission.objects.get(content_type__app_label="mcp_oauth_server", codename="manage_oauth_clients")
        )
        self.operator.user_permissions.add(
            Permission.objects.get(content_type__app_label="mcp_oauth_server", codename="manage_oauth_signing_keys")
        )
        self.owner = user_model.objects.create_user(
            email="rotation-race-owner@example.test",
            password="test-password",
            name="Rotation Race Owner",
            number="rot-race-own-1",
        )
        self.client_record = provision_public_client(
            actor=self.operator,
            owner=self.owner,
            display_name="Rotation Race Client",
            environment="development",
            redirect_uris=["https://client.example.test/race-callback"],
            resource_audiences=["https://mcp.eathub.example"],
            allowed_scopes=["eathub:mcp:read"],
        )
        activate_client(actor=self.operator, client_id=self.client_record.client_id)

        old_key = load_active_signing_key(private_key_pem=self.old_pem, key_id="race-old-key")
        stage_signing_key(
            actor=self.operator, key_id=old_key.key_id, public_jwk=old_key.public_jwk,
            private_key_pem=self.old_pem,
        )
        activate_signing_key(actor=self.operator, key_id=old_key.key_id)
        new_key = load_active_signing_key(private_key_pem=self.new_pem, key_id="race-new-key")
        stage_signing_key(
            actor=self.operator, key_id=new_key.key_id, public_jwk=new_key.public_jwk,
            private_key_pem=self.new_pem,
        )
        self.request = type("TokenRequest", (), {})()
        self.request.user = self.owner
        self.request.client = self.client_record.dot_application
        self.request.resource = "https://mcp.eathub.example"

    def test_rotation_waits_for_inflight_issuance_then_keeps_old_key_verifiable(self):
        from mcp_oauth_server.models import OAuthSigningKey
        from mcp_oauth_server.signing_key_lifecycle import (
            activate_signing_key, get_published_public_jwks,
        )
        from mcp_oauth_spike.jwt_issuer import issue_member_access_token
        import jwt

        locked_and_resolving = Event()
        release_issuance = Event()
        result = {}

        from mcp_oauth_server.signing_key_encryption import decrypt_private_key as decrypt_original

        def blocking_decrypt(**kwargs):
            locked_and_resolving.set()
            if not release_issuance.wait(timeout=10):
                raise TimeoutError("Test did not release token issuance.")
            return decrypt_original(**kwargs)

        def issue():
            close_old_connections()
            try:
                request = type("TokenRequest", (), {})()
                request.user_id = self.owner.pk
                request.user = get_user_model().objects.get(pk=self.owner.pk)
                request.client = self.client_record.dot_application
                request.resource = "https://mcp.eathub.example"
                with override_settings(
                    MCP_OAUTH_JWT_ISSUER="https://auth.eathub.example/oauth",
                    MCP_OAUTH_JWT_RESOURCE_AUDIENCE="https://mcp.eathub.example",
                    MCP_OAUTH_JWT_PRIVATE_KEY="",
                    MCP_OAUTH_JWT_KEY_ID="",
                    MCP_OAUTH_JWT_ALGORITHM="RS256",
                ):
                    with patch("mcp_oauth_server.signing_key_encryption.decrypt_private_key", side_effect=blocking_decrypt):
                        with transaction.atomic():
                            token = issue_member_access_token(
                                {"expires_in": 300, "scope": "eathub:mcp:read"}, request,
                            )
                result["token"] = token
            finally:
                close_old_connections()

        def rotate():
            close_old_connections()
            try:
                with transaction.atomic():
                    return activate_signing_key(
                        actor=get_user_model().objects.get(pk=self.operator.pk),
                        key_id="race-new-key",
                    ).status
            finally:
                close_old_connections()

        with ThreadPoolExecutor(max_workers=2) as pool:
            issuance = pool.submit(issue)
            self.assertTrue(locked_and_resolving.wait(timeout=10))
            rotation = pool.submit(rotate)
            try:
                release_issuance.set()
                issuance.result(timeout=15)
                self.assertEqual(rotation.result(timeout=15), OAuthSigningKey.Status.ACTIVE)
            finally:
                release_issuance.set()

        self.assertEqual(jwt.get_unverified_header(result["token"])["kid"], "race-old-key")
        old = OAuthSigningKey.objects.get(key_id="race-old-key")
        new = OAuthSigningKey.objects.get(key_id="race-new-key")
        self.assertEqual(old.status, OAuthSigningKey.Status.VERIFY_ONLY)
        self.assertEqual(new.status, OAuthSigningKey.Status.ACTIVE)
        self.assertEqual(
            {key["kid"] for key in get_published_public_jwks()["keys"]},
            {"race-old-key", "race-new-key"},
        )


    def test_exclusive_root_reencryption_waits_for_inflight_token_issuance(self):
        from django.test import override_settings
        from mcp_oauth_server.models import OAuthSigningKey, OAuthSigningKeyRotationAuditEvent
        from mcp_oauth_server.signing_key_lifecycle import reencrypt_signing_keys_for_root_rotation
        from mcp_oauth_server.signing_key_encryption import decrypt_private_key as decrypt_original
        from mcp_oauth_spike.jwt_issuer import issue_member_access_token
        import jwt

        keyring = {
            1: base64.b64encode(b"r" * 32).decode("ascii"),
            2: base64.b64encode(b"s" * 32).decode("ascii"),
        }
        decrypt_entered = Event()
        release_issuance = Event()
        rotation_entered = Event()
        result = {}
        settings_override = override_settings(
            MCP_OAUTH_SIGNING_ENCRYPTION_KEYS=keyring,
            MCP_OAUTH_SIGNING_ENCRYPTION_ACTIVE_VERSION=2,
            MCP_OAUTH_JWT_ISSUER="https://auth.eathub.example/oauth",
            MCP_OAUTH_JWT_RESOURCE_AUDIENCE="https://mcp.eathub.example",
            MCP_OAUTH_JWT_PRIVATE_KEY="",
            MCP_OAUTH_JWT_KEY_ID="",
            MCP_OAUTH_JWT_ALGORITHM="RS256",
        )
        settings_override.enable()
        self.addCleanup(settings_override.disable)

        def blocking_decrypt(**kwargs):
            decrypt_entered.set()
            if not release_issuance.wait(timeout=10):
                raise TimeoutError("Test did not release token issuance.")
            return decrypt_original(**kwargs)

        def issue():
            close_old_connections()
            try:
                request = type("TokenRequest", (), {})()
                request.user = get_user_model().objects.get(pk=self.owner.pk)
                request.client = self.client_record.dot_application
                request.resource = "https://mcp.eathub.example"
                with patch("mcp_oauth_server.signing_key_encryption.decrypt_private_key", side_effect=blocking_decrypt):
                    with transaction.atomic():
                        result["token"] = issue_member_access_token(
                            {"expires_in": 300, "scope": "eathub:mcp:read"}, request,
                        )
            finally:
                close_old_connections()

        def rotate():
            close_old_connections()
            try:
                actor = get_user_model().objects.get(pk=self.operator.pk)
                rotation_entered.set()
                return reencrypt_signing_keys_for_root_rotation(
                    actor=actor, source_root_key_version=1, target_root_key_version=2,
                )
            finally:
                close_old_connections()

        with ThreadPoolExecutor(max_workers=2) as pool:
            issuance = pool.submit(issue)
            self.assertTrue(decrypt_entered.wait(timeout=10))
            rotation = pool.submit(rotate)
            self.assertTrue(rotation_entered.wait(timeout=10))
            try:
                sleep(0.2)
                self.assertFalse(rotation.done(), "Exclusive rotation must wait for the in-flight shared issuer lock.")
                release_issuance.set()
                issuance.result(timeout=15)
                rotation_result = rotation.result(timeout=15)
            finally:
                release_issuance.set()

        self.assertEqual(jwt.get_unverified_header(result["token"])["kid"], "race-old-key")
        self.assertEqual(rotation_result["source_root_key_version"], 1)
        self.assertEqual(rotation_result["target_root_key_version"], 2)
        self.assertEqual(rotation_result["changed_key_count"], 2)
        self.assertEqual(OAuthSigningKey.objects.filter(root_key_version=1).count(), 0)
        self.assertEqual(OAuthSigningKey.objects.filter(root_key_version=2).count(), 2)
        self.assertEqual(
            OAuthSigningKeyRotationAuditEvent.objects.filter(
                source_root_key_version=1, target_root_key_version=2, changed_key_count=2,
            ).count(),
            1,
        )


    def test_inflight_exclusive_rotation_finishes_before_new_token_issuance(self):
        from django.test import override_settings
        from mcp_oauth_server.models import OAuthSigningKeyRotationAuditEvent
        from mcp_oauth_server.signing_key_encryption import acquire_signing_key_ring_exclusive_lock
        from mcp_oauth_server.signing_key_lifecycle import reencrypt_signing_keys_for_root_rotation
        from mcp_oauth_spike.jwt_issuer import issue_member_access_token
        import jwt

        keyring = {
            1: base64.b64encode(b"r" * 32).decode("ascii"),
            2: base64.b64encode(b"s" * 32).decode("ascii"),
        }
        exclusive_acquired = Event()
        release_rotation = Event()
        issuance_started = Event()
        shared_lock_attempted = Event()
        result = {}
        settings_override = override_settings(
            MCP_OAUTH_SIGNING_ENCRYPTION_KEYS=keyring,
            MCP_OAUTH_SIGNING_ENCRYPTION_ACTIVE_VERSION=2,
            MCP_OAUTH_JWT_ISSUER="https://auth.eathub.example/oauth",
            MCP_OAUTH_JWT_RESOURCE_AUDIENCE="https://mcp.eathub.example",
            MCP_OAUTH_JWT_PRIVATE_KEY="",
            MCP_OAUTH_JWT_KEY_ID="",
            MCP_OAUTH_JWT_ALGORITHM="RS256",
        )
        settings_override.enable()
        self.addCleanup(settings_override.disable)

        def pause_with_exclusive_lock():
            acquire_signing_key_ring_exclusive_lock()
            exclusive_acquired.set()
            if not release_rotation.wait(timeout=10):
                raise TimeoutError("Test did not release root-key rotation.")

        def rotate():
            close_old_connections()
            try:
                actor = get_user_model().objects.get(pk=self.operator.pk)
                with patch(
                    "mcp_oauth_server.signing_key_lifecycle.acquire_signing_key_ring_exclusive_lock",
                    side_effect=pause_with_exclusive_lock,
                ):
                    return reencrypt_signing_keys_for_root_rotation(
                        actor=actor, source_root_key_version=1, target_root_key_version=2,
                    )
            finally:
                close_old_connections()

        def issue():
            close_old_connections()
            try:
                request = type("TokenRequest", (), {})()
                request.user = get_user_model().objects.get(pk=self.owner.pk)
                request.client = self.client_record.dot_application
                request.resource = "https://mcp.eathub.example"
                issuance_started.set()
                from mcp_oauth_server.signing_key_encryption import (
                    acquire_signing_key_ring_shared_lock as acquire_shared_original,
                )
                def observe_shared_lock():
                    shared_lock_attempted.set()
                    acquire_shared_original()
                with patch(
                    "mcp_oauth_server.signing_key_encryption.acquire_signing_key_ring_shared_lock",
                    side_effect=observe_shared_lock,
                ):
                    with transaction.atomic():
                        result["token"] = issue_member_access_token(
                            {"expires_in": 300, "scope": "eathub:mcp:read"}, request,
                        )
            finally:
                close_old_connections()

        with ThreadPoolExecutor(max_workers=2) as pool:
            rotation = pool.submit(rotate)
            self.assertTrue(exclusive_acquired.wait(timeout=10))
            issuance = pool.submit(issue)
            self.assertTrue(issuance_started.wait(timeout=10))
            self.assertTrue(shared_lock_attempted.wait(timeout=10))
            try:
                sleep(0.2)
                self.assertFalse(issuance.done(), "Token issuance must wait while exclusive root rotation is in flight.")
                release_rotation.set()
                rotation_result = rotation.result(timeout=15)
                issuance.result(timeout=15)
            finally:
                release_rotation.set()

        self.assertEqual(rotation_result["changed_key_count"], 2)
        self.assertEqual(jwt.get_unverified_header(result["token"])["kid"], "race-old-key")
        self.assertEqual(OAuthSigningKeyRotationAuditEvent.objects.count(), 1)
