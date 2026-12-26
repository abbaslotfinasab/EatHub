import base64
from datetime import timedelta

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from django.contrib.auth import get_user_model
from django.core.exceptions import ImproperlyConfigured, PermissionDenied, ValidationError
from django.db import DatabaseError, IntegrityError, connection, transaction
from django.test import TestCase, override_settings, skipUnlessDBFeature
from django.utils import timezone

from .encryption import SigningKeyEncryptionError, decrypt_private_key, encrypt_private_key
from .models import SigningKey
from .services import activate_signing_key, get_published_public_jwks, load_active_private_key, rewrap_signing_key, stage_signing_key


def _keypair(key_id="test-key"):
    private = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pem = private.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
    numbers = private.public_key().public_numbers()
    b64 = lambda n: base64.urlsafe_b64encode(n.to_bytes((n.bit_length()+7)//8, "big")).rstrip(b"=").decode("ascii")
    jwk = {"kty":"RSA","use":"sig","alg":"RS256","kid":key_id,"n":b64(numbers.n),"e":b64(numbers.e)}
    return pem, jwk


@override_settings(MCP_SIGNING_KEYS_ROOT_KEY="", MCP_SIGNING_KEYS_ROOT_KEYRING_JSON="", MCP_SIGNING_KEYS_ACTIVE_ROOT_KEY_VERSION="")
class SigningKeyEncryptionTests(TestCase):
    def test_missing_runtime_root_key_fails_closed(self):
        with self.assertRaises(ImproperlyConfigured):
            encrypt_private_key(private_key_pem=b"pem", key_id="k1")

    @override_settings(MCP_SIGNING_KEYS_ROOT_KEY=base64.b64encode(b"x" * 32).decode("ascii"))
    def test_legacy_single_key_maps_to_version_one(self):
        encrypted, version = encrypt_private_key(private_key_pem=b"private pem", key_id="key-1")
        self.assertEqual(version, 1)
        self.assertEqual(decrypt_private_key(encrypted_private_key=encrypted, key_id="key-1", version=1), b"private pem")

    @override_settings(
        MCP_SIGNING_KEYS_ROOT_KEY="",
        MCP_SIGNING_KEYS_ROOT_KEYRING_JSON='{"1":"' + base64.b64encode(b"x" * 32).decode("ascii") + '","2":"' + base64.b64encode(b"y" * 32).decode("ascii") + '"}',
        MCP_SIGNING_KEYS_ACTIVE_ROOT_KEY_VERSION="2",
    )
    def test_encrypt_uses_active_version_and_decrypts_exact_recorded_version(self):
        encrypted, version = encrypt_private_key(private_key_pem=b"private pem", key_id="key-1")
        self.assertEqual(version, 2)
        self.assertEqual(decrypt_private_key(encrypted_private_key=encrypted, key_id="key-1", version=2), b"private pem")
        with self.assertRaises(SigningKeyEncryptionError):
            decrypt_private_key(encrypted_private_key=encrypted, key_id="key-1", version=1)

    @override_settings(
        MCP_SIGNING_KEYS_ROOT_KEY="",
        MCP_SIGNING_KEYS_ROOT_KEYRING_JSON='{"1":"' + base64.b64encode(b"x" * 32).decode("ascii") + '","2":"' + base64.b64encode(b"y" * 32).decode("ascii") + '"}',
        MCP_SIGNING_KEYS_ACTIVE_ROOT_KEY_VERSION="2",
    )
    def test_decrypt_uses_old_version_even_when_new_version_is_active(self):
        with override_settings(MCP_SIGNING_KEYS_ACTIVE_ROOT_KEY_VERSION="1"):
            encrypted, version = encrypt_private_key(private_key_pem=b"old pem", key_id="old-key")
        self.assertEqual(version, 1)
        self.assertEqual(decrypt_private_key(encrypted_private_key=encrypted, key_id="old-key", version=1), b"old pem")

    @override_settings(MCP_SIGNING_KEYS_ROOT_KEY="", MCP_SIGNING_KEYS_ROOT_KEYRING_JSON='{"1":"bad","1":"duplicate"}', MCP_SIGNING_KEYS_ACTIVE_ROOT_KEY_VERSION="1")
    def test_duplicate_json_labels_fail_closed(self):
        with self.assertRaises(ImproperlyConfigured):
            encrypt_private_key(private_key_pem=b"private pem", key_id="key-1")

    @override_settings(MCP_SIGNING_KEYS_ROOT_KEY="", MCP_SIGNING_KEYS_ROOT_KEYRING_JSON="{", MCP_SIGNING_KEYS_ACTIVE_ROOT_KEY_VERSION="1")
    def test_malformed_json_fails_closed(self):
        with self.assertRaises(ImproperlyConfigured):
            encrypt_private_key(private_key_pem=b"private pem", key_id="key-1")

    @override_settings(MCP_SIGNING_KEYS_ROOT_KEY="", MCP_SIGNING_KEYS_ROOT_KEYRING_JSON="{}", MCP_SIGNING_KEYS_ACTIVE_ROOT_KEY_VERSION="1")
    def test_empty_keyring_fails_closed(self):
        with self.assertRaises(ImproperlyConfigured):
            encrypt_private_key(private_key_pem=b"private pem", key_id="key-1")

    @override_settings(MCP_SIGNING_KEYS_ROOT_KEY="", MCP_SIGNING_KEYS_ROOT_KEYRING_JSON='{"01":"' + base64.b64encode(b"x" * 32).decode("ascii") + '"}', MCP_SIGNING_KEYS_ACTIVE_ROOT_KEY_VERSION="1")
    def test_noncanonical_version_label_fails_closed(self):
        with self.assertRaises(ImproperlyConfigured):
            encrypt_private_key(private_key_pem=b"private pem", key_id="key-1")

    @override_settings(MCP_SIGNING_KEYS_ROOT_KEY="", MCP_SIGNING_KEYS_ROOT_KEYRING_JSON='{"1":"' + base64.b64encode(b"x" * 16).decode("ascii") + '"}', MCP_SIGNING_KEYS_ACTIVE_ROOT_KEY_VERSION="1")
    def test_wrong_root_key_size_fails_closed(self):
        with self.assertRaises(ImproperlyConfigured):
            encrypt_private_key(private_key_pem=b"private pem", key_id="key-1")

    @override_settings(MCP_SIGNING_KEYS_ROOT_KEY="", MCP_SIGNING_KEYS_ROOT_KEYRING_JSON='{"1":"' + base64.b64encode(b"x" * 32).decode("ascii") + '"}', MCP_SIGNING_KEYS_ACTIVE_ROOT_KEY_VERSION="2")
    def test_active_version_missing_from_keyring_fails_closed(self):
        with self.assertRaises(ImproperlyConfigured):
            encrypt_private_key(private_key_pem=b"private pem", key_id="key-1")

    @override_settings(MCP_SIGNING_KEYS_ROOT_KEY="", MCP_SIGNING_KEYS_ROOT_KEYRING_JSON='{"1":"' + base64.b64encode(b"x" * 32).decode("ascii") + '"}', MCP_SIGNING_KEYS_ACTIVE_ROOT_KEY_VERSION="1")
    def test_referenced_unknown_root_key_version_fails_closed(self):
        encrypted, _ = encrypt_private_key(private_key_pem=b"private pem", key_id="key-1")
        with self.assertRaises(ImproperlyConfigured):
            decrypt_private_key(encrypted_private_key=encrypted, key_id="key-1", version=2)

    @override_settings(
        MCP_SIGNING_KEYS_ROOT_KEY="",
        MCP_SIGNING_KEYS_ROOT_KEYRING_JSON='{"1":"' + base64.b64encode(b"x" * 32).decode("ascii") + '","2":"' + base64.b64encode(b"y" * 32).decode("ascii") + '"}',
        MCP_SIGNING_KEYS_ACTIVE_ROOT_KEY_VERSION="2",
    )
    def test_wrong_root_key_fails_authentication(self):
        encrypted, _ = encrypt_private_key(private_key_pem=b"private pem", key_id="key-1")
        with override_settings(MCP_SIGNING_KEYS_ROOT_KEYRING_JSON='{"1":"' + base64.b64encode(b"x" * 32).decode("ascii") + '","2":"' + base64.b64encode(b"z" * 32).decode("ascii") + '"}'):
            with self.assertRaises(SigningKeyEncryptionError):
                decrypt_private_key(encrypted_private_key=encrypted, key_id="key-1", version=2)


@override_settings(MCP_SIGNING_KEYS_ROOT_KEY=base64.b64encode(b"z" * 32).decode("ascii"), MCP_SIGNING_KEYS_ROOT_KEYRING_JSON="", MCP_SIGNING_KEYS_ACTIVE_ROOT_KEY_VERSION="")
class SigningKeyLifecycleTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(email="operator@example.test", password="unused", name="Operator")
        from django.contrib.auth.models import Permission
        permission = Permission.objects.get(codename="manage_signing_keys", content_type__app_label="mcp_signing_keys")
        self.user.user_permissions.add(permission)

    def test_stage_and_activate_publishes_only_public_jwk(self):
        pem, jwk = _keypair()
        key = stage_signing_key(actor=self.user, key_id="test-key", public_jwk=jwk, private_key_pem=pem)
        self.assertEqual(key.status, SigningKey.Status.STAGED)
        self.assertNotIn(pem.decode(), key.encrypted_private_key)
        self.assertEqual(get_published_public_jwks(), {"keys": []})
        activate_signing_key(actor=self.user, key_id=key.key_id)
        published = get_published_public_jwks()
        self.assertEqual(published, {"keys": [jwk]})
        self.assertEqual(set(published["keys"][0]), {"kty", "use", "alg", "kid", "n", "e"})
        loaded = load_active_private_key(key_id=key.key_id)
        self.assertEqual(loaded.public_key().public_numbers().n, int.from_bytes(base64.urlsafe_b64decode(jwk["n"] + "=" * (-len(jwk["n"]) % 4)), "big"))

    def test_non_operator_cannot_stage(self):
        other = get_user_model().objects.create_user(email="other@example.test", password="unused", name="Other", number="operator-test-2")
        pem, jwk = _keypair()
        with self.assertRaises(PermissionDenied):
            stage_signing_key(actor=other, key_id="test-key", public_jwk=jwk, private_key_pem=pem)

    def test_private_material_is_immutable(self):
        pem, jwk = _keypair()
        key = stage_signing_key(actor=self.user, key_id="test-key", public_jwk=jwk, private_key_pem=pem)
        key.encrypted_private_key = "v1:tampered"
        with self.assertRaises(ValidationError):
            key.save()



    @skipUnlessDBFeature("supports_transactions")
    def test_root_key_rewrap_preserves_signing_identity_and_is_idempotent(self):
        if connection.vendor != "postgresql":
            self.skipTest("Signing-key rewrap requires PostgreSQL trigger enforcement.")
        old_pem, old_jwk = _keypair("rewrap-key")
        key = stage_signing_key(actor=self.user, key_id="rewrap-key", public_jwk=old_jwk, private_key_pem=old_pem)
        activate_signing_key(actor=self.user, key_id=key.key_id)
        key.refresh_from_db()
        original_ciphertext = key.encrypted_private_key
        original_status = key.status
        original_activated_at = key.activated_at

        ring = (
            '{"1":"' + base64.b64encode(b"z" * 32).decode("ascii")
            + '","2":"' + base64.b64encode(b"w" * 32).decode("ascii") + '"}'
        )
        with override_settings(
            MCP_SIGNING_KEYS_ROOT_KEY="",
            MCP_SIGNING_KEYS_ROOT_KEYRING_JSON=ring,
            MCP_SIGNING_KEYS_ACTIVE_ROOT_KEY_VERSION="2",
        ):
            updated = rewrap_signing_key(actor=self.user, key_id=key.key_id)
            self.assertEqual(updated.encryption_key_version, 2)
            self.assertNotEqual(updated.encrypted_private_key, original_ciphertext)
            self.assertEqual(updated.status, original_status)
            self.assertEqual(updated.key_id, "rewrap-key")
            self.assertEqual(updated.public_jwk, old_jwk)
            self.assertEqual(updated.activated_at, original_activated_at)
            loaded = load_active_private_key(key_id=key.key_id)
            self.assertEqual(loaded.public_key().public_numbers(), serialization.load_pem_private_key(old_pem, password=None).public_key().public_numbers())
            event = updated.audit_events.get(action="root_key_rewrapped")
            self.assertEqual(event.details, {"from_version": 1, "to_version": 2})
            count = updated.audit_events.count()
            again = rewrap_signing_key(actor=self.user, key_id=key.key_id)
            self.assertEqual(again.encrypted_private_key, updated.encrypted_private_key)
            self.assertEqual(again.audit_events.count(), count)

    def test_database_rejects_unapproved_ciphertext_update(self):
        pem, jwk = _keypair("blocked-rewrap")
        key = stage_signing_key(actor=self.user, key_id="blocked-rewrap", public_jwk=jwk, private_key_pem=pem)
        if connection.vendor != "postgresql":
            self.skipTest("PostgreSQL trigger enforcement is required.")
        with self.assertRaises(DatabaseError):
            with transaction.atomic():
                SigningKey.objects.filter(pk=key.pk).update(
                    encrypted_private_key="v1:unapproved",
                    encryption_key_version=2,
                )

    def test_database_audit_events_are_append_only(self):
        pem, jwk = _keypair("audit-immutable")
        key = stage_signing_key(actor=self.user, key_id="audit-immutable", public_jwk=jwk, private_key_pem=pem)
        event = key.audit_events.first()
        if connection.vendor != "postgresql":
            self.skipTest("PostgreSQL trigger enforcement is required.")
        with self.assertRaises(DatabaseError):
            with transaction.atomic():
                type(event).objects.filter(pk=event.pk).update(action="tampered")

    def test_rotation_keeps_previous_public_key_only_during_overlap(self):
        first_pem, first_jwk = _keypair("first-key")
        first = stage_signing_key(actor=self.user, key_id="first-key", public_jwk=first_jwk, private_key_pem=first_pem)
        activate_signing_key(actor=self.user, key_id=first.key_id)
        second_pem, second_jwk = _keypair("second-key")
        second = stage_signing_key(actor=self.user, key_id="second-key", public_jwk=second_jwk, private_key_pem=second_pem)
        activated_at = timezone.now()
        activate_signing_key(actor=self.user, key_id=second.key_id, now=activated_at)
        during = get_published_public_jwks(now=activated_at + timedelta(minutes=29))
        self.assertEqual({item["kid"] for item in during["keys"]}, {"first-key", "second-key"})
        after = get_published_public_jwks(now=activated_at + timedelta(minutes=31))
        self.assertEqual(after, {"keys": [second_jwk]})
