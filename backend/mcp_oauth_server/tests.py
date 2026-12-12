"""Security tests for EatHub-owned OAuth signing primitives."""

import base64

import jwt
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from django.test import SimpleTestCase

from mcp_oauth_server.signing import (
    SigningConfigurationError,
    build_jwks,
    load_active_signing_key,
    sign_access_token,
)


class OAuthSigningPrimitiveTests(SimpleTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        cls.private_pem = cls.private_key.private_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PrivateFormat.PKCS8,
            encryption_algorithm=serialization.NoEncryption(),
        )
        cls.public_pem = cls.private_key.public_key().public_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PublicFormat.SubjectPublicKeyInfo,
        )

    def test_signs_fixed_rs256_access_token_and_verifies_signature(self):
        key = load_active_signing_key(private_key_pem=self.private_pem, key_id="active-2026")
        token = sign_access_token(
            {"iss": "https://auth.eathub.ir", "sub": "member-1", "aud": "https://mcp.eathub.ir"},
            key,
        )
        header = jwt.get_unverified_header(token)
        self.assertEqual(header, {"alg": "RS256", "typ": "at+jwt", "kid": "active-2026"})
        claims = jwt.decode(
            token,
            self.public_pem,
            algorithms=["RS256"],
            issuer="https://auth.eathub.ir",
            audience="https://mcp.eathub.ir",
        )
        self.assertEqual(claims["sub"], "member-1")

    def test_jwks_contains_only_public_rsa_parameters(self):
        key = load_active_signing_key(private_key_pem=self.private_pem, key_id="key-1")
        jwks = build_jwks([key])
        self.assertEqual(set(jwks), {"keys"})
        jwk = jwks["keys"][0]
        self.assertEqual(jwk["kty"], "RSA")
        self.assertEqual(jwk["use"], "sig")
        self.assertEqual(jwk["alg"], "RS256")
        self.assertEqual(jwk["kid"], "key-1")
        self.assertTrue(jwk["n"])
        self.assertEqual(jwk["e"], "AQAB")
        self.assertTrue({"d", "p", "q", "dp", "dq", "qi"}.isdisjoint(jwk))

        decoded_n = int.from_bytes(base64.urlsafe_b64decode(jwk["n"] + "=="), "big")
        self.assertEqual(decoded_n, self.private_key.public_key().public_numbers().n)

    def test_rejects_missing_or_invalid_key_configuration(self):
        invalid = [
            {"private_key_pem": b"", "key_id": "key-1"},
            {"private_key_pem": b"not a pem", "key_id": "key-1"},
            {"private_key_pem": self.private_pem, "key_id": "bad key id"},
            {"private_key_pem": self.private_pem, "key_id": "key-1", "algorithm": "HS256"},
        ]
        for kwargs in invalid:
            with self.subTest(kwargs=kwargs):
                with self.assertRaises(SigningConfigurationError):
                    load_active_signing_key(**kwargs)

    def test_rejects_weak_and_non_rsa_private_keys(self):
        weak = rsa.generate_private_key(public_exponent=65537, key_size=1024)
        weak_pem = weak.private_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PrivateFormat.PKCS8,
            encryption_algorithm=serialization.NoEncryption(),
        )
        ec_key = None
        from cryptography.hazmat.primitives.asymmetric import ec
        ec_key = ec.generate_private_key(ec.SECP256R1())
        ec_pem = ec_key.private_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PrivateFormat.PKCS8,
            encryption_algorithm=serialization.NoEncryption(),
        )
        for pem in (weak_pem, ec_pem):
            with self.subTest(key_type=type(pem).__name__):
                with self.assertRaises(SigningConfigurationError):
                    load_active_signing_key(private_key_pem=pem, key_id="key-1")

    def test_rejects_duplicate_kids_in_jwks(self):
        key = load_active_signing_key(private_key_pem=self.private_pem, key_id="same-id")
        with self.assertRaises(SigningConfigurationError):
            build_jwks([key, key])
