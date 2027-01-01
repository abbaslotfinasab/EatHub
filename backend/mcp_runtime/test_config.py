from django.core.exceptions import ImproperlyConfigured
from django.test import SimpleTestCase

from mcp_runtime.config import load_mcp_runtime_config


class McpRuntimeConfigTests(SimpleTestCase):
    def _enabled_env(self, **overrides):
        env = {
            "EATHUB_MCP_ENABLED": "true",
            "EATHUB_MCP_OAUTH_ISSUER": "https://auth.example.test/o",
            "EATHUB_MCP_GUEST_OAUTH_ISSUERS": "https://guest.example.test/o",
            "EATHUB_MCP_RESOURCE_AUDIENCE": "https://mcp.example.test/",
            "EATHUB_MCP_ALLOWED_CLIENT_IDS_BY_ISSUER": (
                '{"https://auth.example.test/o":["member-client"],'
                '"https://guest.example.test/o":["guest-client"]}'
            ),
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
        self.assertEqual(config.guest_issuers, frozenset())

    def test_invalid_enable_flag_is_rejected_instead_of_silently_disabling(self):
        with self.assertRaises(ImproperlyConfigured):
            load_mcp_runtime_config({"EATHUB_MCP_ENABLED": "truue"})

    def test_explicit_false_enable_flag_keeps_runtime_disabled(self):
        config = load_mcp_runtime_config({"EATHUB_MCP_ENABLED": "false"})
        self.assertFalse(config.enabled)

    def test_enabled_runtime_requires_https_member_guest_issuers_and_audience(self):
        with self.assertRaises(ImproperlyConfigured):
            load_mcp_runtime_config({"EATHUB_MCP_ENABLED": "true"})
        with self.assertRaises(ImproperlyConfigured):
            load_mcp_runtime_config(self._enabled_env(EATHUB_MCP_GUEST_OAUTH_ISSUERS=""))

    def test_enabled_runtime_rejects_http_member_or_guest_issuer(self):
        with self.assertRaises(ImproperlyConfigured):
            load_mcp_runtime_config(self._enabled_env(EATHUB_MCP_OAUTH_ISSUER="http://auth.example.test"))
        with self.assertRaises(ImproperlyConfigured):
            load_mcp_runtime_config(self._enabled_env(EATHUB_MCP_GUEST_OAUTH_ISSUERS="http://guest.example.test"))

    def test_member_issuer_cannot_be_repeated_as_guest_issuer(self):
        with self.assertRaises(ImproperlyConfigured):
            load_mcp_runtime_config(
                self._enabled_env(EATHUB_MCP_GUEST_OAUTH_ISSUERS="https://auth.example.test/o")
            )

    def test_duplicate_guest_issuers_are_rejected(self):
        with self.assertRaises(ImproperlyConfigured):
            load_mcp_runtime_config(
                self._enabled_env(
                    EATHUB_MCP_GUEST_OAUTH_ISSUERS=(
                        "https://guest.example.test/o,https://guest.example.test/o"
                    )
                )
            )

    def test_enabled_runtime_requires_complete_issuer_specific_client_allow_lists(self):
        with self.assertRaises(ImproperlyConfigured):
            load_mcp_runtime_config(self._enabled_env(EATHUB_MCP_ALLOWED_CLIENT_IDS_BY_ISSUER="{}"))
        with self.assertRaises(ImproperlyConfigured):
            load_mcp_runtime_config(self._enabled_env(
                EATHUB_MCP_ALLOWED_CLIENT_IDS_BY_ISSUER=(
                    '{"https://auth.example.test/o":["member-client"],'
                    '"https://guest.example.test/o":[]}'
                )
            ))
        with self.assertRaises(ImproperlyConfigured):
            load_mcp_runtime_config(self._enabled_env(
                EATHUB_MCP_ALLOWED_CLIENT_IDS_BY_ISSUER=(
                    '{"https://auth.example.test/o":["member-client"],'
                    '"https://guest.example.test/o":["guest-client","guest-client"]}'
                )
            ))

    def test_valid_enabled_configuration_preserves_exact_oauth_identifiers(self):
        config = load_mcp_runtime_config(self._enabled_env())
        self.assertTrue(config.enabled)
        self.assertEqual(config.issuer, "https://auth.example.test/o")
        self.assertEqual(config.guest_issuers, frozenset({"https://guest.example.test/o"}))
        # Issuer and audience are security identifiers: trailing slash is significant.
        self.assertEqual(config.audience, "https://mcp.example.test/")
        self.assertEqual(config.allowed_client_ids_by_issuer["https://auth.example.test/o"], frozenset({"member-client"}))
        self.assertEqual(config.allowed_client_ids_by_issuer["https://guest.example.test/o"], frozenset({"guest-client"}))

    def test_supported_unified_disclosure_purposes_are_accepted(self):
        for purpose in (
            "business_onboarding",
            "account_access_management",
            "restaurant_order_management",
            "customer_menu_browsing",
        ):
            with self.subTest(purpose=purpose):
                config = load_mcp_runtime_config(
                    self._enabled_env(EATHUB_MCP_DISCLOSURE_PURPOSE=purpose)
                )
                self.assertEqual(config.disclosure_purpose, purpose)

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
