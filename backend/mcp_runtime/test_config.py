from django.core.exceptions import ImproperlyConfigured
from django.test import SimpleTestCase

from mcp_runtime.config import load_mcp_runtime_config


class McpRuntimeConfigTests(SimpleTestCase):
    def test_runtime_is_disabled_by_default_without_exposing_route_prerequisites(self):
        config = load_mcp_runtime_config({})
        self.assertFalse(config.enabled)
        self.assertEqual(config.path, "/mcp/v1")
        self.assertEqual(config.allowed_client_ids, frozenset())

    def test_enabled_runtime_requires_https_issuer_and_audience(self):
        with self.assertRaises(ImproperlyConfigured):
            load_mcp_runtime_config({"EATHUB_MCP_ENABLED": "true"})

    def test_enabled_runtime_rejects_http_issuer(self):
        env = {
            "EATHUB_MCP_ENABLED": "true",
            "EATHUB_MCP_OAUTH_ISSUER": "http://auth.example.test",
            "EATHUB_MCP_RESOURCE_AUDIENCE": "https://mcp.example.test",
            "EATHUB_MCP_ALLOWED_CLIENT_IDS": "chatgpt-client",
            "EATHUB_MCP_DISCLOSURE_PURPOSE": "customer_menu_browsing",
            "CAPABILITY_RATE_LIMIT_REDIS_URL": "rediss://redis.example.test:6379/0",
        }
        with self.assertRaises(ImproperlyConfigured):
            load_mcp_runtime_config(env)

    def test_enabled_runtime_requires_registered_clients_and_redis(self):
        env = {
            "EATHUB_MCP_ENABLED": "true",
            "EATHUB_MCP_OAUTH_ISSUER": "https://auth.example.test/o",
            "EATHUB_MCP_RESOURCE_AUDIENCE": "https://mcp.example.test",
            "EATHUB_MCP_DISCLOSURE_PURPOSE": "customer_menu_browsing",
        }
        with self.assertRaises(ImproperlyConfigured):
            load_mcp_runtime_config(env)

    def test_valid_enabled_configuration_is_explicit_and_read_only_purpose_scoped(self):
        env = {
            "EATHUB_MCP_ENABLED": "true",
            "EATHUB_MCP_OAUTH_ISSUER": "https://auth.example.test/o",
            "EATHUB_MCP_RESOURCE_AUDIENCE": "https://mcp.example.test/",
            "EATHUB_MCP_ALLOWED_CLIENT_IDS": "chatgpt-client, staging-client",
            "EATHUB_MCP_DISCLOSURE_PURPOSE": "customer_menu_browsing",
            "CAPABILITY_RATE_LIMIT_REDIS_URL": "rediss://redis.example.test:6379/0",
        }
        config = load_mcp_runtime_config(env)
        self.assertTrue(config.enabled)
        self.assertEqual(config.issuer, "https://auth.example.test/o")
        self.assertEqual(config.audience, "https://mcp.example.test")
        self.assertEqual(config.allowed_client_ids, frozenset({"chatgpt-client", "staging-client"}))

    def test_non_menu_disclosure_purpose_is_rejected(self):
        env = {
            "EATHUB_MCP_ENABLED": "true",
            "EATHUB_MCP_OAUTH_ISSUER": "https://auth.example.test/o",
            "EATHUB_MCP_RESOURCE_AUDIENCE": "https://mcp.example.test",
            "EATHUB_MCP_ALLOWED_CLIENT_IDS": "chatgpt-client",
            "EATHUB_MCP_DISCLOSURE_PURPOSE": "order_submission",
            "CAPABILITY_RATE_LIMIT_REDIS_URL": "redis://localhost:6379/0",
        }
        with self.assertRaises(ImproperlyConfigured):
            load_mcp_runtime_config(env)
