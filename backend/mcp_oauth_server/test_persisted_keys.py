"""Tests for persisted signing-key adapters and public-only JWKS publication."""
import base64
from unittest import TestCase
from unittest.mock import patch

from cryptography.hazmat.primitives.asymmetric import rsa

from mcp_oauth_server.persisted_keys import load_active_signing_key_from_store, load_published_public_signing_keys_from_store
from mcp_oauth_server.signing import PublicSigningKey, SigningConfigurationError, SigningKey, build_jwks


def _public_jwk(private_key, key_id="persisted-key"):
    numbers = private_key.public_key().public_numbers()
    def encode(number):
        return base64.urlsafe_b64encode(number.to_bytes((number.bit_length() + 7) // 8, "big")).rstrip(b"=").decode("ascii")
    return {"kty": "RSA", "use": "sig", "alg": "RS256", "kid": key_id,
            "n": encode(numbers.n), "e": encode(numbers.e)}


class PersistedSigningKeyAdapterTests(TestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)

    def test_active_signer_loads_only_requested_active_persisted_key(self):
        with patch("mcp_signing_keys.services.load_active_private_key", return_value=self.private_key) as loader:
            key = load_active_signing_key_from_store(key_id="persisted-key")
        loader.assert_called_once_with(key_id="persisted-key")
        self.assertIsInstance(key, SigningKey)
        self.assertIs(key.private_key, self.private_key)
        self.assertEqual(key.key_id, "persisted-key")

    def test_active_signer_rejects_missing_key_id_without_store_access(self):
        with patch("mcp_signing_keys.services.load_active_private_key") as loader:
            with self.assertRaises(SigningConfigurationError):
                load_active_signing_key_from_store(key_id=" ")
        loader.assert_not_called()

    def test_active_signer_hides_store_and_keyring_errors(self):
        with patch("mcp_signing_keys.services.load_active_private_key", side_effect=RuntimeError("sensitive backend detail")):
            with self.assertRaisesRegex(SigningConfigurationError, "unavailable") as raised:
                load_active_signing_key_from_store(key_id="persisted-key")
        self.assertNotIn("sensitive backend detail", str(raised.exception))

    def test_jwks_adapter_returns_public_only_records_without_decrypting_private_keys(self):
        jwk = _public_jwk(self.private_key)
        with patch("mcp_signing_keys.services.get_published_public_jwks", return_value={"keys": [jwk]}) as provider:
            keys = load_published_public_signing_keys_from_store()
        provider.assert_called_once_with()
        self.assertEqual(build_jwks(keys), {"keys": [jwk]})
        self.assertTrue({"d", "p", "q", "dp", "dq", "qi"}.isdisjoint(build_jwks(keys)["keys"][0]))

    def test_jwks_adapter_preserves_active_and_verify_only_public_keys(self):
        active = _public_jwk(self.private_key, "active")
        verify_only = _public_jwk(rsa.generate_private_key(public_exponent=65537, key_size=2048), "verify-only")
        with patch("mcp_signing_keys.services.get_published_public_jwks", return_value={"keys": [active, verify_only]}):
            keys = load_published_public_signing_keys_from_store()
        self.assertEqual({key.key_id for key in keys}, {"active", "verify-only"})

    def test_public_key_projection_rejects_private_or_mismatched_jwk_members(self):
        jwk = _public_jwk(self.private_key)
        with self.assertRaises(SigningConfigurationError):
            PublicSigningKey(key_id="persisted-key", public_jwk={**jwk, "d": "private"})
        with self.assertRaises(SigningConfigurationError):
            PublicSigningKey(key_id="other-key", public_jwk=jwk)
        with self.assertRaises(SigningConfigurationError):
            PublicSigningKey(key_id="persisted-key", public_jwk={**jwk, "alg": "HS256"})

    def test_jwks_rejects_duplicate_public_key_ids(self):
        public_key = PublicSigningKey(key_id="persisted-key", public_jwk=_public_jwk(self.private_key))
        with self.assertRaises(SigningConfigurationError):
            build_jwks([public_key, public_key])

    def test_public_only_key_cannot_be_used_for_token_signing(self):
        public_key = PublicSigningKey(key_id="persisted-key", public_jwk=_public_jwk(self.private_key))
        from mcp_oauth_server.signing import sign_access_token
        with self.assertRaises(SigningConfigurationError):
            sign_access_token({}, public_key, issuer="https://auth.example.test",
                              resource_audience="https://mcp.example.test", max_lifetime_seconds=300)
