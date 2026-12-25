import base64
from datetime import timedelta

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from django.contrib.auth import get_user_model
from django.core.exceptions import ImproperlyConfigured, PermissionDenied, ValidationError
from django.test import TestCase, override_settings
from django.utils import timezone

from .encryption import SigningKeyEncryptionError, decrypt_private_key, encrypt_private_key
from .models import SigningKey
from .services import activate_signing_key, get_published_public_jwks, load_active_private_key, stage_signing_key


def _keypair(key_id="test-key"):
    private = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pem = private.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
    numbers = private.public_key().public_numbers()
    b64 = lambda n: base64.urlsafe_b64encode(n.to_bytes((n.bit_length()+7)//8, "big")).rstrip(b"=").decode("ascii")
    jwk = {"kty":"RSA","use":"sig","alg":"RS256","kid":key_id,"n":b64(numbers.n),"e":b64(numbers.e)}
    return pem, jwk


@override_settings(MCP_SIGNING_KEYS_ROOT_KEY="")
class SigningKeyEncryptionTests(TestCase):
    def test_missing_runtime_root_key_fails_closed(self):
        with self.assertRaises(ImproperlyConfigured):
            encrypt_private_key(private_key_pem=b"pem", key_id="k1")

    @override_settings(MCP_SIGNING_KEYS_ROOT_KEY=base64.b64encode(b"x" * 32).decode("ascii"))
    def test_round_trip_and_aad_binding(self):
        encrypted, version = encrypt_private_key(private_key_pem=b"private pem", key_id="key-1")
        self.assertEqual(version, 1)
        self.assertEqual(decrypt_private_key(encrypted_private_key=encrypted, key_id="key-1"), b"private pem")
        with self.assertRaises(SigningKeyEncryptionError):
            decrypt_private_key(encrypted_private_key=encrypted, key_id="different-key")

    @override_settings(MCP_SIGNING_KEYS_ROOT_KEY=base64.b64encode(b"x" * 32).decode("ascii"))
    def test_wrong_root_key_fails_authentication(self):
        encrypted, _ = encrypt_private_key(private_key_pem=b"private pem", key_id="key-1")
        with override_settings(MCP_SIGNING_KEYS_ROOT_KEY=base64.b64encode(b"y" * 32).decode("ascii")):
            with self.assertRaises(SigningKeyEncryptionError):
                decrypt_private_key(encrypted_private_key=encrypted, key_id="key-1")


@override_settings(MCP_SIGNING_KEYS_ROOT_KEY=base64.b64encode(b"z" * 32).decode("ascii"))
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
