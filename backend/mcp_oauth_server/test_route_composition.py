"""Tests for provider-neutral, unmounted OAuth URL composition."""
import json

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from django.http import HttpResponse
from django.test import RequestFactory, SimpleTestCase

from mcp_oauth_server.config import load_issuer_config
from mcp_oauth_server.route_composition import (
    build_guest_oauth_urlpatterns,
    build_oauth_urlpatterns,
)


class OAuthRouteCompositionTests(SimpleTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        private_pem = private_key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
        cls.config = load_issuer_config({
            "MCP_OAUTH_ISSUER": "https://auth.eathub.ir",
            "MCP_OAUTH_RESOURCE_AUDIENCE": "https://mcp.eathub.ir",
            "MCP_OAUTH_SIGNING_PRIVATE_KEY": private_pem,
            "MCP_OAUTH_SIGNING_KEY_ID": "route-test-key",
            "MCP_OAUTH_ACCESS_TOKEN_TTL_SECONDS": 300,
        })

    def setUp(self):
        self.factory = RequestFactory()
        self.authorization_view = lambda request: HttpResponse("authorization")
        self.token_view = lambda request: HttpResponse("token")
        self.provider_calls = []

    def build(self, **overrides):
        values = {
            "issuer_config": self.config,
            "authorization_view": self.authorization_view,
            "token_view": self.token_view,
            "signing_keys_provider": lambda: self.provider_calls.append(True) or [self.config.signing_key],
            "authorization_endpoint": "https://auth.eathub.ir/oauth/authorize/",
            "token_endpoint": "https://auth.eathub.ir/oauth/token/",
            "jwks_uri": "https://auth.eathub.ir/.well-known/jwks.json",
        }
        values.update(overrides)
        return build_oauth_urlpatterns(**values)

    def test_builds_injected_authorization_and_token_routes_plus_first_party_public_routes(self):
        patterns = self.build()
        self.assertEqual(
            [pattern.name for pattern in patterns],
            [
                "eathub-oauth-authorize",
                "eathub-oauth-token",
                "eathub-oauth-discovery",
                "eathub-oauth-jwks",
            ],
        )
        self.assertIs(patterns[0].callback, self.authorization_view)
        self.assertIs(patterns[1].callback, self.token_view)
        self.assertEqual(patterns[0].pattern._route, "oauth/authorize/")
        self.assertEqual(patterns[1].pattern._route, "oauth/token/")
        self.assertEqual(patterns[2].pattern._route, ".well-known/oauth-authorization-server")
        self.assertEqual(patterns[3].pattern._route, ".well-known/jwks.json")

        discovery = patterns[2].callback(self.factory.get("/.well-known/oauth-authorization-server"))
        metadata = json.loads(discovery.content)
        self.assertEqual(metadata["authorization_endpoint"], "https://auth.eathub.ir/oauth/authorize/")
        self.assertEqual(metadata["token_endpoint"], "https://auth.eathub.ir/oauth/token/")
        self.assertEqual(metadata["jwks_uri"], "https://auth.eathub.ir/.well-known/jwks.json")

        jwks = patterns[3].callback(self.factory.get("/.well-known/jwks.json"))
        public_key = json.loads(jwks.content)["keys"][0]
        self.assertEqual(public_key["kid"], "route-test-key")
        self.assertTrue({"d", "p", "q", "dp", "dq", "qi"}.isdisjoint(public_key))
        self.assertEqual(self.provider_calls, [True])

    def test_rejects_endpoint_path_that_does_not_match_registered_route(self):
        with self.assertRaisesRegex(ValueError, "match its registered route"):
            self.build(authorization_endpoint="https://auth.eathub.ir/not-the-route/")

    def test_rejects_cross_origin_endpoint(self):
        with self.assertRaisesRegex(ValueError, "configured issuer HTTPS origin"):
            self.build(token_endpoint="https://attacker.example/oauth/token/")

    def test_rejects_duplicate_or_ambiguous_routes(self):
        with self.assertRaisesRegex(ValueError, "must be unique"):
            self.build(token_route="oauth/authorize/")
        for route in ("/oauth/authorize/", "../authorize/", "oauth//authorize/", "oauth/<str:id>/"):
            with self.subTest(route=route), self.assertRaises(ValueError):
                self.build(authorization_route=route)

    def test_requires_explicit_provider_views_and_public_key_provider(self):
        for name in ("authorization_view", "token_view", "signing_keys_provider"):
            with self.subTest(name=name), self.assertRaises(TypeError):
                self.build(**{name: None})

    def test_composes_guest_http_adapters_and_public_metadata_without_mounting(self):
        patterns = build_guest_oauth_urlpatterns(
            issuer_config=self.config,
            registered_clients={"chatgpt-client": {"https://chatgpt.com/aip/g-123/oauth/callback"}},
            rate_limit_check=lambda request, action: True,
            authorization_endpoint="https://auth.eathub.ir/oauth/authorize/",
            token_endpoint="https://auth.eathub.ir/oauth/token/",
            jwks_uri="https://auth.eathub.ir/.well-known/jwks.json",
        )
        self.assertEqual(
            [pattern.name for pattern in patterns],
            [
                "eathub-oauth-authorize",
                "eathub-oauth-token",
                "eathub-oauth-discovery",
                "eathub-oauth-jwks",
            ],
        )
        self.assertEqual(
            [pattern.pattern._route for pattern in patterns],
            [
                "oauth/authorize/",
                "oauth/token/",
                ".well-known/oauth-authorization-server",
                ".well-known/jwks.json",
            ],
        )
        self.assertTrue(callable(patterns[0].callback))
        self.assertTrue(callable(patterns[1].callback))
        metadata = json.loads(
            patterns[2].callback(self.factory.get("/.well-known/oauth-authorization-server")).content
        )
        self.assertEqual(metadata["issuer"], self.config.issuer)
        self.assertEqual(metadata["authorization_endpoint"], "https://auth.eathub.ir/oauth/authorize/")

    def test_guest_composition_rejects_a_resource_other_than_the_issuer_audience(self):
        with self.assertRaisesRegex(ValueError, "match the configured issuer audience"):
            build_guest_oauth_urlpatterns(
                issuer_config=self.config,
                registered_clients={"chatgpt-client": {"https://chatgpt.com/callback"}},
                rate_limit_check=lambda request, action: True,
                expected_resource="https://attacker.example",
                authorization_endpoint="https://auth.eathub.ir/oauth/authorize/",
                token_endpoint="https://auth.eathub.ir/oauth/token/",
                jwks_uri="https://auth.eathub.ir/.well-known/jwks.json",
            )
