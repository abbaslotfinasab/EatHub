"""Compatibility and security-configuration checks for the DOT spike.

These tests do not certify OAuth flows, JWT issuance, MCP token verification,
account linking, or production readiness.
"""

import os
from unittest import skipUnless

from django.conf import settings
from django.test import SimpleTestCase


@skipUnless(
    os.environ.get("DJANGO_SETTINGS_MODULE") == "EatHub.settings_mcp_oauth_spike",
    "OAuth provider compatibility tests run only with isolated spike settings.",
)
class OAuthAuthorizationServerMetadataTests(SimpleTestCase):
    def test_metadata_endpoint_is_available(self):
        response = self.client.get("/o/.well-known/oauth-authorization-server")

        self.assertEqual(response.status_code, 200)
        metadata = response.json()
        self.assertTrue(metadata["issuer"].endswith("/o"))
        self.assertTrue(metadata["authorization_endpoint"].endswith("/o/authorize/"))
        self.assertTrue(metadata["token_endpoint"].endswith("/o/token/"))

    def test_authorization_code_metadata_advertises_s256_pkce(self):
        response = self.client.get("/o/.well-known/oauth-authorization-server")

        self.assertEqual(response.status_code, 200)
        metadata = response.json()
        self.assertIn("authorization_code", metadata["grant_types_supported"])
        self.assertEqual(metadata["code_challenge_methods_supported"], ["S256"])

    def test_refresh_tokens_rotate_and_reuse_protection_is_enabled(self):
        provider = settings.OAUTH2_PROVIDER

        self.assertTrue(provider["ROTATE_REFRESH_TOKEN"])
        self.assertTrue(provider["REFRESH_TOKEN_REUSE_PROTECTION"])
        self.assertTrue(provider["COMPLIANT_BCP_RFC9700_REFRESH_TOKEN"])

    def test_bearer_tokens_are_redacted_at_rest_without_refresh_grace(self):
        provider = settings.OAUTH2_PROVIDER

        self.assertTrue(provider["COMPLIANT_BCP_RFC9700_TOKEN_STORAGE"])
        self.assertEqual(provider["REFRESH_TOKEN_GRACE_PERIOD_SECONDS"], 0)

    def test_pkce_is_required_and_plain_method_is_rejected(self):
        provider = settings.OAUTH2_PROVIDER

        self.assertTrue(provider["PKCE_REQUIRED"])
        self.assertTrue(provider["COMPLIANT_BCP_RFC9700_PKCE_METHOD"])
        self.assertTrue(provider["COMPLIANT_BCP_RFC9700_PKCE_REQUIRED"])
