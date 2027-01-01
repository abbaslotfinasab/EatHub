"""Tests for persisted first-party OAuth issuer configuration."""

from unittest.mock import patch

from django.test import SimpleTestCase

from mcp_oauth_server.config import (
    IssuerConfigurationError,
    load_persisted_issuer_config,
)
from mcp_oauth_server.signing import SigningKey


class PersistedIssuerConfigTests(SimpleTestCase):
    def setUp(self):
        self.settings = {
            "MCP_OAUTH_ISSUER": "https://auth.eathub.ir",
            "MCP_OAUTH_RESOURCE_AUDIENCE": "https://mcp.eathub.ir",
            "MCP_OAUTH_ACCESS_TOKEN_TTL_SECONDS": 600,
            "MCP_OAUTH_SIGNING_KEY_ID": "active-production-key",
        }

    @patch("mcp_oauth_server.persisted_keys.load_active_signing_key_from_store")
    def test_preserves_exact_issuer_and_resource_identifiers(self, load_key):
        from cryptography.hazmat.primitives.asymmetric import rsa

        load_key.return_value = SigningKey(
            key_id="active-production-key",
            private_key=rsa.generate_private_key(public_exponent=65537, key_size=2048),
        )
        self.settings["MCP_OAUTH_ISSUER"] = "https://auth.eathub.ir/oauth/"
        self.settings["MCP_OAUTH_RESOURCE_AUDIENCE"] = "https://mcp.eathub.ir/v1/"
        config = load_persisted_issuer_config(self.settings)
        self.assertEqual(config.issuer, "https://auth.eathub.ir/oauth/")
        self.assertEqual(config.resource_audience, "https://mcp.eathub.ir/v1/")

    @patch("mcp_oauth_server.persisted_keys.load_active_signing_key_from_store")
    def test_loads_exact_active_key_from_persisted_store(self, load_key):
        from cryptography.hazmat.primitives.asymmetric import rsa

        load_key.return_value = SigningKey(
            key_id="active-production-key",
            private_key=rsa.generate_private_key(public_exponent=65537, key_size=2048),
        )
        config = load_persisted_issuer_config(self.settings)
        load_key.assert_called_once_with(key_id="active-production-key")
        self.assertEqual(config.issuer, "https://auth.eathub.ir")
        self.assertEqual(config.resource_audience, "https://mcp.eathub.ir")
        self.assertEqual(config.access_token_lifetime_seconds, 600)
        self.assertEqual(config.signing_key.key_id, "active-production-key")

    def test_rejects_missing_persisted_key_id_without_loading_store(self):
        self.settings.pop("MCP_OAUTH_SIGNING_KEY_ID")
        with patch("mcp_oauth_server.persisted_keys.load_active_signing_key_from_store") as load_key:
            with self.assertRaises(IssuerConfigurationError):
                load_persisted_issuer_config(self.settings)
        load_key.assert_not_called()

    def test_does_not_accept_inline_private_pem_as_a_fallback(self):
        from cryptography.hazmat.primitives.asymmetric import rsa

        self.settings["MCP_OAUTH_SIGNING_PRIVATE_KEY"] = "not-a-valid-private-key"
        persisted_key = SigningKey(
            key_id="active-production-key",
            private_key=rsa.generate_private_key(public_exponent=65537, key_size=2048),
        )
        with patch("mcp_oauth_server.persisted_keys.load_active_signing_key_from_store", return_value=persisted_key) as load_key:
            config = load_persisted_issuer_config(self.settings)
        load_key.assert_called_once_with(key_id="active-production-key")
        self.assertIs(config.signing_key, persisted_key)

    def test_rejects_whitespace_padded_key_id_before_loading_store(self):
        self.settings["MCP_OAUTH_SIGNING_KEY_ID"] = " active-production-key "
        with patch("mcp_oauth_server.persisted_keys.load_active_signing_key_from_store") as load_key:
            with self.assertRaises(IssuerConfigurationError):
                load_persisted_issuer_config(self.settings)
        load_key.assert_not_called()

    def test_fails_closed_when_persisted_key_is_unavailable(self):
        with patch(
            "mcp_oauth_server.persisted_keys.load_active_signing_key_from_store",
            side_effect=RuntimeError("database/keyring details must not escape"),
        ):
            with self.assertRaisesRegex(IssuerConfigurationError, "persisted OAuth signing key is unavailable"):
                load_persisted_issuer_config(self.settings)

    def test_rejects_wrong_key_returned_by_persisted_adapter(self):
        from cryptography.hazmat.primitives.asymmetric import rsa

        with patch("mcp_oauth_server.persisted_keys.load_active_signing_key_from_store") as load_key:
            load_key.return_value = SigningKey(
                key_id="different-key",
                private_key=rsa.generate_private_key(public_exponent=65537, key_size=2048),
            )
            with self.assertRaisesRegex(IssuerConfigurationError, "unexpected key"):
                load_persisted_issuer_config(self.settings)

    def test_rejects_invalid_issuer_values_before_touching_key_store(self):
        self.settings["MCP_OAUTH_ISSUER"] = "http://auth.eathub.ir"
        with patch("mcp_oauth_server.persisted_keys.load_active_signing_key_from_store") as load_key:
            with self.assertRaises(IssuerConfigurationError):
                load_persisted_issuer_config(self.settings)
        load_key.assert_not_called()
