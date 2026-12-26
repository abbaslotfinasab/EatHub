"""Security tests for EatHub-owned OAuth signing and public metadata."""
import base64
import json
import time

import jwt
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec, rsa
from django.test import RequestFactory, SimpleTestCase

from mcp_oauth_server.signing import (
    SigningConfigurationError, build_jwks, load_active_signing_key, sign_access_token,
)


class OAuthSecurityTests(SimpleTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        cls.private_pem = cls.private_key.private_bytes(
            serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
        )
        cls.public_pem = cls.private_key.public_key().public_bytes(
            serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
        )
        from mcp_oauth_server.config import load_issuer_config
        cls.config = load_issuer_config({
            "MCP_OAUTH_ISSUER": "https://auth.eathub.ir/oauth",
            "MCP_OAUTH_RESOURCE_AUDIENCE": "https://mcp.eathub.ir",
            "MCP_OAUTH_SIGNING_PRIVATE_KEY": cls.private_pem,
            "MCP_OAUTH_SIGNING_KEY_ID": "active-2026",
            "MCP_OAUTH_SIGNING_ALGORITHM": "RS256",
            "MCP_OAUTH_ACCESS_TOKEN_TTL_SECONDS": 600,
        })
        cls.key = cls.config.signing_key

    def valid_claims(self, **overrides):
        now = int(time.time())
        claims = {
            "iss": self.config.issuer, "sub": "member-1",
            "aud": self.config.resource_audience, "exp": now + 300, "iat": now,
            "jti": "token-unique-123", "client_id": "eathub-mcp", "scope": "menu.search_items",
        }
        claims.update(overrides)
        return claims

    def test_signs_valid_rfc9068_claim_contract(self):
        token = sign_access_token(
            self.valid_claims(), self.key, issuer=self.config.issuer,
            resource_audience=self.config.resource_audience,
            max_lifetime_seconds=self.config.access_token_lifetime_seconds,
        )
        self.assertEqual(jwt.get_unverified_header(token), {
            "alg": "RS256", "typ": "at+jwt", "kid": "active-2026",
        })
        decoded = jwt.decode(
            token, self.public_pem, algorithms=["RS256"], issuer=self.config.issuer,
            audience=self.config.resource_audience,
        )
        self.assertEqual(decoded["sub"], "member-1")

    def test_rejects_missing_or_mismatched_required_claims(self):
        invalid = (
            {"sub": None}, {"iss": "https://evil.example"},
            {"aud": "https://other.example"},
            {"aud": ["https://mcp.eathub.ir", "https://other.example"]},
            {"jti": ""},
            {"client_id": ""}, {"scope": ""}, {"exp": True},
            {"iat": "now"}, {"exp": int(time.time()) - 1},
            {"exp": int(time.time()) + 901},
        )
        for override in invalid:
            with self.subTest(override=override), self.assertRaises(SigningConfigurationError):
                sign_access_token(
                    self.valid_claims(**override), self.key, issuer=self.config.issuer,
                    resource_audience=self.config.resource_audience,
                    max_lifetime_seconds=900,
                )
        with self.assertRaises(SigningConfigurationError):
            sign_access_token(
                {"iss": self.config.issuer}, self.key, issuer=self.config.issuer,
                resource_audience=self.config.resource_audience, max_lifetime_seconds=900,
            )

    def test_jwks_is_public_only_and_rejects_duplicate_kids(self):
        jwks = build_jwks([self.key])
        jwk = jwks["keys"][0]
        self.assertEqual(jwk["e"], "AQAB")
        self.assertTrue({"d", "p", "q", "dp", "dq", "qi"}.isdisjoint(jwk))
        decoded_n = int.from_bytes(base64.urlsafe_b64decode(jwk["n"] + "=="), "big")
        self.assertEqual(decoded_n, self.private_key.public_key().public_numbers().n)
        with self.assertRaises(SigningConfigurationError):
            build_jwks([self.key, self.key])

    def test_rejects_weak_and_non_rsa_signing_keys(self):
        weak = rsa.generate_private_key(public_exponent=65537, key_size=1024)
        weak_pem = weak.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
        ec_key = ec.generate_private_key(ec.SECP256R1())
        ec_pem = ec_key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
        for pem in (weak_pem, ec_pem, b"not pem"):
            with self.subTest(key=pem[:10]), self.assertRaises(SigningConfigurationError):
                load_active_signing_key(private_key_pem=pem, key_id="test-key")

    def test_metadata_requires_exact_issuer_origin(self):
        from mcp_oauth_server.metadata import MetadataConfigurationError, build_authorization_server_metadata
        kwargs = dict(
            authorization_endpoint="https://auth.eathub.ir/oauth/authorize",
            token_endpoint="https://auth.eathub.ir/oauth/token",
            jwks_uri="https://auth.eathub.ir/.well-known/jwks.json",
        )
        metadata = build_authorization_server_metadata(self.config, **kwargs)
        self.assertEqual(metadata["issuer"], self.config.issuer)
        self.assertEqual(metadata["code_challenge_methods_supported"], ["S256"])
        for field in ("authorization_endpoint", "token_endpoint", "jwks_uri"):
            bad = dict(kwargs)
            bad[field] = "https://attacker.example/resource"
            with self.subTest(field=field), self.assertRaises(MetadataConfigurationError):
                build_authorization_server_metadata(self.config, **bad)
        bad = dict(kwargs)
        bad["jwks_uri"] = "https://auth.eathub.ir:444/.well-known/jwks.json"
        with self.assertRaises(MetadataConfigurationError):
            build_authorization_server_metadata(self.config, **bad)

    def test_discovery_and_jwks_views_are_get_only_and_cache_at_most_five_minutes(self):
        from mcp_oauth_server.views import create_discovery_view, create_jwks_view
        factory = RequestFactory()
        discovery = create_discovery_view(
            self.config, authorization_endpoint="https://auth.eathub.ir/oauth/authorize",
            token_endpoint="https://auth.eathub.ir/oauth/token",
            jwks_uri="https://auth.eathub.ir/.well-known/jwks.json",
        )
        response = discovery(factory.get("/.well-known/oauth-authorization-server"))
        self.assertEqual(response.status_code, 200)
        self.assertIn("max-age=300", response["Cache-Control"])
        self.assertEqual(discovery(factory.post("/.well-known/oauth-authorization-server")).status_code, 405)
        calls = []
        jwks_view = create_jwks_view(lambda: calls.append(1) or [self.key], cache_max_age=60)
        jwks_response = jwks_view(factory.get("/.well-known/jwks.json"))
        self.assertEqual(json.loads(jwks_response.content)["keys"][0]["kid"], "active-2026")
        self.assertEqual(calls, [1])
        self.assertEqual(jwks_view(factory.post("/.well-known/jwks.json")).status_code, 405)

    def test_rejects_cache_lifetime_over_five_minutes(self):
        from mcp_oauth_server.views import create_jwks_view
        for age in (301, 3600, True, -1, "60"):
            with self.subTest(age=age), self.assertRaises(ValueError):
                create_jwks_view(lambda: [self.key], cache_max_age=age)
