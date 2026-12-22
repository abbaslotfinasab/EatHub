from django.core.exceptions import ImproperlyConfigured
from django.test import SimpleTestCase

from mcp_runtime.config import load_mcp_runtime_config


class McpRuntimeConfigTests(SimpleTestCase):
    def _enabled_env(self, **overrides):
        env = {
            "EATHUB_MCP_ENABLED": "true",
            "EATHUB_MCP_OAUTH_ISSUER": "https://auth.example.test/o",
            "EATHUB_MCP_RESOURCE_AUDIENCE": "https://mcp.example.test/",
            "EATHUB_MCP_ALLOWED_CLIENT_IDS": "chatgpt-client, staging-client",
            "EATHUB_MCP_DISCLOSURE_PURPOSE": "customer_menu_browsing",
            "CAPABILITY_RATE_LIMIT_REDIS_URL": "rediss://redis.example.test:6379/0",
        }
        env.update(overrides)
        return env

    def test_runtime_is_disabled_by_default_without_exposing_route_prerequisites(self):
        config = load_mcp_runtime_config({})
        self.assertFalse(config.enabled)
        self.assertEqual(config.path, "/mcp/v1")
        self.assertEqual(config.allowed_client_ids, frozenset())

    def test_invalid_enable_flag_is_rejected_instead_of_silently_disabling(self):
        with self.assertRaises(ImproperlyConfigured):
            load_mcp_runtime_config({"EATHUB_MCP_ENABLED": "truue"})

    def test_explicit_false_enable_flag_keeps_runtime_disabled(self):
        config = load_mcp_runtime_config({"EATHUB_MCP_ENABLED": "false"})
        self.assertFalse(config.enabled)

    def test_enabled_runtime_requires_https_issuer_and_audience(self):
        with self.assertRaises(ImproperlyConfigured):
            load_mcp_runtime_config({"EATHUB_MCP_ENABLED": "true"})

    def test_enabled_runtime_rejects_http_issuer(self):
        with self.assertRaises(ImproperlyConfigured):
            load_mcp_runtime_config(self._enabled_env(EATHUB_MCP_OAUTH_ISSUER="http://auth.example.test"))

    def test_enabled_runtime_requires_registered_clients_and_redis(self):
        with self.assertRaises(ImproperlyConfigured):
            load_mcp_runtime_config(self._enabled_env(EATHUB_MCP_ALLOWED_CLIENT_IDS=" , "))

    def test_valid_enabled_configuration_preserves_exact_oauth_identifiers(self):
        config = load_mcp_runtime_config(self._enabled_env())
        self.assertTrue(config.enabled)
        self.assertEqual(config.issuer, "https://auth.example.test/o")
        # Issuer and audience are security identifiers: trailing slash is significant.
        self.assertEqual(config.audience, "https://mcp.example.test/")
        self.assertEqual(config.allowed_client_ids, frozenset({"chatgpt-client", "staging-client"}))

    def test_restaurant_order_management_purpose_is_supported(self):
        config = load_mcp_runtime_config(
            self._enabled_env(
                EATHUB_MCP_DISCLOSURE_PURPOSE="restaurant_order_management"
            )
        )
        self.assertEqual(config.disclosure_purpose, "restaurant_order_management")

    def test_customer_cart_management_purpose_is_supported(self):
        config = load_mcp_runtime_config(
            self._enabled_env(
                EATHUB_MCP_DISCLOSURE_PURPOSE="customer_cart_management"
            )
        )
        self.assertEqual(config.disclosure_purpose, "customer_cart_management")

    def test_unknown_disclosure_purpose_is_rejected(self):
        with self.assertRaises(ImproperlyConfigured):
            load_mcp_runtime_config(
                self._enabled_env(EATHUB_MCP_DISCLOSURE_PURPOSE="order_submission")
            )

    def test_invalid_url_authority_and_redis_port_are_rejected(self):
        with self.assertRaises(ImproperlyConfigured):
            load_mcp_runtime_config(self._enabled_env(EATHUB_MCP_RESOURCE_AUDIENCE="https://mcp.example.test:99999"))
        with self.assertRaises(ImproperlyConfigured):
            load_mcp_runtime_config(self._enabled_env(CAPABILITY_RATE_LIMIT_REDIS_URL="redis:///0"))

    def test_non_absolute_or_ambiguous_path_is_rejected(self):
        with self.assertRaises(ImproperlyConfigured):
            load_mcp_runtime_config(self._enabled_env(EATHUB_MCP_PATH="//attacker/mcp"))
