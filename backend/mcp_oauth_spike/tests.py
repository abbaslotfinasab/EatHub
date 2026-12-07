"""Compatibility checks for the candidate Django OAuth Toolkit release.

These tests prove only that the authorization-server discovery endpoint can
run with EatHub's current Django settings. They do not certify OAuth flows,
MCP token verification, account linking, or production readiness.
"""

from django.conf import settings
from django.test import SimpleTestCase
from django.test import tag
from unittest import skipUnless


@skipUnless(
    settings.SETTINGS_MODULE == "EatHub.settings_mcp_oauth_spike",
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
