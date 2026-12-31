"""Tests for one-host, multi-issuer OAuth route composition."""
import json

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from django.http import HttpResponse
from django.test import RequestFactory, SimpleTestCase

from mcp_oauth_server.config import load_issuer_config
from mcp_oauth_server.multi_issuer_route_composition import (
    build_eathub_multi_issuer_oauth_urlpatterns,
)


def _issuer(issuer: str, key_id: str, audience: str = "https://mcp.eathub.ir"):
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pem = key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    )
    return load_issuer_config({
        "MCP_OAUTH_ISSUER": issuer,
        "MCP_OAUTH_RESOURCE_AUDIENCE": audience,
        "MCP_OAUTH_SIGNING_PRIVATE_KEY": pem,
        "MCP_OAUTH_SIGNING_KEY_ID": key_id,
        "MCP_OAUTH_ACCESS_TOKEN_TTL_SECONDS": 300,
    })


class MultiIssuerRouteCompositionTests(SimpleTestCase):
    def setUp(self):
        self.member = _issuer("https://auth.eathub.ir/member", "member-key")
        self.guest = _issuer("https://auth.eathub.ir/guest", "guest-key")
        self.factory = RequestFactory()
        self.member_authorize = lambda request: HttpResponse("member authorize")
        self.member_token = lambda request: HttpResponse("member token")

    def build(self, **overrides):
        values = {
            "member_issuer_config": self.member,
            "member_authorization_view": self.member_authorize,
            "member_token_view": self.member_token,
            "member_signing_keys_provider": lambda: [self.member.signing_key],
            "guest_issuer_config": self.guest,
            "guest_registered_clients": {
                "chatgpt-guest": {"https://chatgpt.com/aip/g-123/oauth/callback"}
            },
            "guest_rate_limit_check": lambda request, action: True,
            "authorization_endpoint_origin": "https://auth.eathub.ir",
        }
        values.update(overrides)
        return build_eathub_multi_issuer_oauth_urlpatterns(**values)

    def test_composes_both_issuers_under_disjoint_routes_and_metadata(self):
        patterns = self.build()
        routes = [pattern.pattern._route for pattern in patterns]
        self.assertEqual(len(routes), 8)
        self.assertEqual(len(set(routes)), 8)
        self.assertEqual(len({pattern.name for pattern in patterns}), 8)
        self.assertEqual(routes[:4], [
            "member/oauth/authorize/",
            "member/oauth/token/",
            "member/.well-known/oauth-authorization-server",
            "member/.well-known/jwks.json",
        ])
        self.assertEqual(routes[4:], [
            "guest/oauth/authorize/",
            "guest/oauth/token/",
            "guest/.well-known/oauth-authorization-server",
            "guest/.well-known/jwks.json",
        ])
        self.assertIs(patterns[0].callback, self.member_authorize)
        self.assertIs(patterns[1].callback, self.member_token)

        member_metadata = json.loads(
            patterns[2].callback(self.factory.get("/member/.well-known/oauth-authorization-server")).content
        )
        guest_metadata = json.loads(
            patterns[6].callback(self.factory.get("/guest/.well-known/oauth-authorization-server")).content
        )
        self.assertEqual(member_metadata["issuer"], self.member.issuer)
        self.assertEqual(guest_metadata["issuer"], self.guest.issuer)
        self.assertNotEqual(member_metadata["issuer"], guest_metadata["issuer"])
        self.assertEqual(member_metadata["authorization_endpoint"], "https://auth.eathub.ir/member/oauth/authorize/")
        self.assertEqual(guest_metadata["authorization_endpoint"], "https://auth.eathub.ir/guest/oauth/authorize/")

    def test_guest_authorization_route_is_disjoint_from_member_adapter(self):
        patterns = self.build()
        self.assertIsNot(patterns[4].callback, self.member_authorize)
        self.assertEqual(patterns[4].pattern._route, "guest/oauth/authorize/")

    def test_rejects_reused_issuer_identity(self):
        with self.assertRaisesRegex(ValueError, "must be distinct"):
            self.build(guest_issuer_config=self.member)

    def test_rejects_a_different_resource_audience(self):
        other = _issuer(
            "https://auth.eathub.ir/guest-other",
            "guest-other-key",
            audience="https://other.eathub.ir",
        )
        with self.assertRaisesRegex(ValueError, "same MCP resource audience"):
            self.build(guest_issuer_config=other)

    def test_rejects_endpoint_origin_with_path_or_credentials(self):
        for origin in (
            "https://auth.eathub.ir/member",
            "https://user:pass@auth.eathub.ir",
            "http://auth.eathub.ir",
        ):
            with self.subTest(origin=origin), self.assertRaises(ValueError):
                self.build(authorization_endpoint_origin=origin)
