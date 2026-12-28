from unittest import TestCase

from accounts.capabilities.business_menu_read import VERSION
from mcp_sdk_spike.business_menu_read_composition import (
    BUSINESS_MENU_READ_PUBLICATION_ALLOWLIST,
    build_business_menu_read_mcp_capability_adapter,
    build_business_menu_read_oauth_scope_policy,
)
from mcp_sdk_spike.token_validation_contract import OAuthScopeDeniedError


class BusinessMenuReadCompositionTests(TestCase):
    def test_exact_versioned_publication_allowlist(self):
        self.assertEqual(BUSINESS_MENU_READ_PUBLICATION_ALLOWLIST, {
            "menus.list": ("menus.list", VERSION),
            "menus.get": ("menus.get", VERSION),
        })

    def test_tools_require_read_scope(self):
        policy = build_business_menu_read_oauth_scope_policy()
        for capability_id in ("menus.list", "menus.get"):
            policy.authorize(capability_id=capability_id, granted_scopes=frozenset({"eathub:mcp:read"}))
            with self.assertRaises(OAuthScopeDeniedError):
                policy.authorize(capability_id=capability_id, granted_scopes=frozenset())

    def test_factory_requires_explicit_rate_limiter(self):
        with self.assertRaises(ValueError):
            build_business_menu_read_mcp_capability_adapter(
                token_validator=object(), principal_resolver=object(),
                expected_issuer="https://issuer.example",
                expected_audience="https://resource.example",
                allowed_client_ids=frozenset({"client"}), rate_limiter=None,
            )
