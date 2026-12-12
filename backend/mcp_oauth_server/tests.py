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


class OAuthIssuerConfigurationTests(SimpleTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        cls.private_pem = cls.private_key.private_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PrivateFormat.PKCS8,
            encryption_algorithm=serialization.NoEncryption(),
        )

    def _settings(self, **overrides):
        values = {
            "MCP_OAUTH_ISSUER": "https://auth.eathub.ir/oauth",
            "MCP_OAUTH_RESOURCE_AUDIENCE": "https://mcp.eathub.ir",
            "MCP_OAUTH_SIGNING_PRIVATE_KEY": self.private_pem,
            "MCP_OAUTH_SIGNING_KEY_ID": "active-2026",
            "MCP_OAUTH_SIGNING_ALGORITHM": "RS256",
            "MCP_OAUTH_ACCESS_TOKEN_TTL_SECONDS": 900,
        }
        values.update(overrides)
        return values

    def test_loads_complete_explicit_configuration(self):
        from mcp_oauth_server.config import load_issuer_config

        config = load_issuer_config(self._settings())
        self.assertEqual(config.issuer, "https://auth.eathub.ir/oauth")
        self.assertEqual(config.resource_audience, "https://mcp.eathub.ir")
        self.assertEqual(config.signing_key.key_id, "active-2026")
        self.assertEqual(config.access_token_lifetime_seconds, 900)

    def test_rejects_missing_or_non_https_issuer_and_audience(self):
        from mcp_oauth_server.config import IssuerConfigurationError, load_issuer_config

        for key, value in (
            ("MCP_OAUTH_ISSUER", None),
            ("MCP_OAUTH_ISSUER", "http://auth.eathub.ir"),
            ("MCP_OAUTH_ISSUER", "https://user:pass@auth.eathub.ir"),
            ("MCP_OAUTH_ISSUER", "https://auth.eathub.ir?debug=1"),
            ("MCP_OAUTH_RESOURCE_AUDIENCE", "http://mcp.eathub.ir"),
            ("MCP_OAUTH_RESOURCE_AUDIENCE", "https://mcp.eathub.ir#fragment"),
        ):
            with self.subTest(key=key, value=value):
                with self.assertRaises(IssuerConfigurationError):
                    load_issuer_config(self._settings(**{key: value}))

    def test_rejects_missing_signing_key_and_unbounded_lifetime(self):
        from mcp_oauth_server.config import IssuerConfigurationError, load_issuer_config

        for overrides in (
            {"MCP_OAUTH_SIGNING_PRIVATE_KEY": ""},
            {"MCP_OAUTH_SIGNING_KEY_ID": ""},
            {"MCP_OAUTH_ACCESS_TOKEN_TTL_SECONDS": 0},
            {"MCP_OAUTH_ACCESS_TOKEN_TTL_SECONDS": 901},
            {"MCP_OAUTH_ACCESS_TOKEN_TTL_SECONDS": True},
        ):
            with self.subTest(overrides=overrides):
                with self.assertRaises(IssuerConfigurationError):
                    load_issuer_config(self._settings(**overrides))


class OAuthPublicMetadataTests(SimpleTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        cls.private_pem = cls.private_key.private_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PrivateFormat.PKCS8,
            encryption_algorithm=serialization.NoEncryption(),
        )

    def _config(self):
        from mcp_oauth_server.config import load_issuer_config

        return load_issuer_config({
            "MCP_OAUTH_ISSUER": "https://auth.eathub.ir/oauth",
            "MCP_OAUTH_RESOURCE_AUDIENCE": "https://mcp.eathub.ir",
            "MCP_OAUTH_SIGNING_PRIVATE_KEY": self.private_pem,
            "MCP_OAUTH_SIGNING_KEY_ID": "active-2026",
            "MCP_OAUTH_SIGNING_ALGORITHM": "RS256",
            "MCP_OAUTH_ACCESS_TOKEN_TTL_SECONDS": 600,
        })

    def test_builds_minimal_authorization_server_metadata(self):
        from mcp_oauth_server.metadata import build_authorization_server_metadata

        metadata = build_authorization_server_metadata(
            self._config(),
            authorization_endpoint="https://auth.eathub.ir/oauth/authorize",
            token_endpoint="https://auth.eathub.ir/oauth/token",
            jwks_uri="https://auth.eathub.ir/.well-known/jwks.json",
        )
        self.assertEqual(metadata["issuer"], "https://auth.eathub.ir/oauth")
        self.assertEqual(metadata["response_types_supported"], ["code"])
        self.assertEqual(metadata["grant_types_supported"], ["authorization_code"])
        self.assertEqual(metadata["code_challenge_methods_supported"], ["S256"])
        self.assertNotIn("refresh_token", metadata["grant_types_supported"])
        self.assertNotIn("registration_endpoint", metadata)

    def test_rejects_non_https_or_ambiguous_endpoint_urls(self):
        from mcp_oauth_server.metadata import MetadataConfigurationError, build_authorization_server_metadata

        invalid_urls = (
            "http://auth.eathub.ir/authorize",
            "https://user:pass@auth.eathub.ir/authorize",
            "https://auth.eathub.ir/authorize?debug=1",
            "https://auth.eathub.ir/authorize#fragment",
            "https://auth.eathub.ir:invalid/authorize",
        )
        for invalid in invalid_urls:
            with self.subTest(url=invalid):
                with self.assertRaises(MetadataConfigurationError):
                    build_authorization_server_metadata(
                        self._config(),
                        authorization_endpoint=invalid,
                        token_endpoint="https://auth.eathub.ir/oauth/token",
                        jwks_uri="https://auth.eathub.ir/.well-known/jwks.json",
                    )

    def test_jwks_document_is_public_only(self):
        from mcp_oauth_server.metadata import build_jwks_document

        key = load_active_signing_key(private_key_pem=self.private_pem, key_id="active-2026")
        document = build_jwks_document([key])
        self.assertEqual(set(document), {"keys"})
        self.assertEqual(document["keys"][0]["kid"], "active-2026")
        self.assertTrue({"d", "p", "q", "dp", "dq", "qi"}.isdisjoint(document["keys"][0]))


class OAuthHttpViewTests(SimpleTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        cls.private_pem = cls.private_key.private_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PrivateFormat.PKCS8,
            encryption_algorithm=serialization.NoEncryption(),
        )

    def _config_and_key(self):
        from mcp_oauth_server.config import load_issuer_config

        config = load_issuer_config({
            "MCP_OAUTH_ISSUER": "https://auth.eathub.ir/oauth",
            "MCP_OAUTH_RESOURCE_AUDIENCE": "https://mcp.eathub.ir",
            "MCP_OAUTH_SIGNING_PRIVATE_KEY": self.private_pem,
            "MCP_OAUTH_SIGNING_KEY_ID": "active-2026",
            "MCP_OAUTH_SIGNING_ALGORITHM": "RS256",
            "MCP_OAUTH_ACCESS_TOKEN_TTL_SECONDS": 600,
        })
        key = load_active_signing_key(private_key_pem=self.private_pem, key_id="active-2026")
        return config, key

    def test_discovery_view_serves_metadata_get_only_with_public_cache_headers(self):
        import json
        from django.test import RequestFactory
        from mcp_oauth_server.views import create_discovery_view

        config, _ = self._config_and_key()
        view = create_discovery_view(
            config,
            authorization_endpoint="https://auth.eathub.ir/oauth/authorize",
            token_endpoint="https://auth.eathub.ir/oauth/token",
            jwks_uri="https://auth.eathub.ir/.well-known/jwks.json",
            cache_max_age=120,
        )
        factory = RequestFactory()
        response = view(factory.get("/.well-known/oauth-authorization-server"))
        self.assertEqual(response.status_code, 200)
        body = json.loads(response.content)
        self.assertEqual(body["issuer"], config.issuer)
        self.assertEqual(body["code_challenge_methods_supported"], ["S256"])
        self.assertIn("public", response["Cache-Control"])
        self.assertIn("max-age=120", response["Cache-Control"])
        self.assertEqual(response["X-Content-Type-Options"], "nosniff")
        self.assertEqual(view(factory.post("/.well-known/oauth-authorization-server")).status_code, 405)

    def test_jwks_view_serves_only_public_keys_and_resolves_provider_per_request(self):
        import json
        from django.test import RequestFactory
        from mcp_oauth_server.views import create_jwks_view

        _, key = self._config_and_key()
        calls = []
        view = create_jwks_view(lambda: calls.append("called") or [key], cache_max_age=60)
        factory = RequestFactory()
        response = view(factory.get("/.well-known/jwks.json"))
        self.assertEqual(response.status_code, 200)
        jwks = json.loads(response.content)
        self.assertEqual(jwks["keys"][0]["kid"], "active-2026")
        self.assertTrue({"d", "p", "q", "dp", "dq", "qi"}.isdisjoint(jwks["keys"][0]))
        self.assertEqual(calls, ["called"])
        self.assertIn("max-age=60", response["Cache-Control"])
        self.assertEqual(view(factory.post("/.well-known/jwks.json")).status_code, 405)

    def test_http_view_factories_reject_invalid_cache_settings(self):
        from mcp_oauth_server.views import create_jwks_view

        for value in (True, -1, 3601, "300"):
            with self.subTest(value=value):
                with self.assertRaises(ValueError):
                    create_jwks_view(lambda: [], cache_max_age=value)
