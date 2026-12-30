"""Django-backed contract tests for the unified EatHub MCP catalog."""
from django.test import SimpleTestCase

from capabilities.types import ActorType, TenantMode
from mcp_sdk_spike.token_validation_contract import OAuthScopeDeniedError
from mcp_sdk_spike.unified_eathub_composition import (
    DISCLOSURE_PURPOSE_BY_CAPABILITY,
    UNIFIED_EATHUB_PUBLICATION_ALLOWLIST,
    build_unified_eathub_capability_registry,
    build_unified_eathub_oauth_scope_policy,
    build_unified_eathub_trust_domain_registry,
)


class UnifiedEatHubCompositionTests(SimpleTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.registry = build_unified_eathub_capability_registry()
        cls.trust_domains = build_unified_eathub_trust_domain_registry(cls.registry)

    def test_registry_matches_exact_publication_allowlist(self):
        actual = {
            (definition.capability_id, definition.version)
            for definition in self.registry.definitions()
        }
        self.assertEqual(actual, set(UNIFIED_EATHUB_PUBLICATION_ALLOWLIST.values()))
        self.assertEqual(len(actual), 16)

    def test_each_capability_has_an_exact_server_selected_trust_descriptor(self):
        self.assertEqual(
            self.trust_domains.keys(),
            frozenset(UNIFIED_EATHUB_PUBLICATION_ALLOWLIST.values()),
        )
        for capability_id, version in UNIFIED_EATHUB_PUBLICATION_ALLOWLIST.values():
            definition = self.registry.resolve(capability_id, version)
            descriptor = self.trust_domains.resolve(capability_id, version)
            self.assertEqual(
                descriptor.disclosure_purpose,
                DISCLOSURE_PURPOSE_BY_CAPABILITY[capability_id],
            )
            self.assertEqual(descriptor.allowed_actor_types, definition.allowed_actor_types)
            self.assertEqual(descriptor.tenant_mode, definition.tenant_mode)

    def test_guest_menu_is_the_only_anonymous_table_session_capability(self):
        guest = self.registry.resolve("menu.search_items", "1.0.0")
        descriptor = self.trust_domains.resolve("menu.search_items", "1.0.0")
        self.assertEqual(guest.allowed_actor_types, frozenset({ActorType.ANONYMOUS_CUSTOMER}))
        self.assertEqual(guest.tenant_mode, TenantMode.TABLE_SESSION)
        self.assertEqual(descriptor.allowed_actor_types, frozenset({ActorType.ANONYMOUS_CUSTOMER}))
        for definition in self.registry.definitions():
            if definition.capability_id == "menu.search_items":
                continue
            self.assertNotIn(ActorType.ANONYMOUS_CUSTOMER, definition.allowed_actor_types)
            self.assertNotEqual(definition.tenant_mode, TenantMode.TABLE_SESSION)

    def test_member_and_guest_disclosure_purposes_remain_distinct(self):
        self.assertEqual(
            self.trust_domains.resolve("businesses.create", "1.0.0").disclosure_purpose,
            "business_onboarding",
        )
        self.assertEqual(
            self.trust_domains.resolve("invitations.list_mine", "1.1.0").disclosure_purpose,
            "account_access_management",
        )
        self.assertEqual(
            self.trust_domains.resolve("orders.list", "1.0.0").disclosure_purpose,
            "restaurant_order_management",
        )
        self.assertEqual(
            self.trust_domains.resolve("menu.search_items", "1.0.0").disclosure_purpose,
            "customer_menu_browsing",
        )

    def test_oauth_scope_policy_fails_closed_for_unmapped_capabilities(self):
        policy = build_unified_eathub_oauth_scope_policy()
        policy.authorize(
            capability_id="menu.search_items",
            granted_scopes=frozenset({"eathub:menu:search"}),
        )
        policy.authorize(
            capability_id="orders.list",
            granted_scopes=frozenset({"eathub:orders:read"}),
        )
        policy.authorize(
            capability_id="orders.refund",
            granted_scopes=frozenset({"eathub:orders:write"}),
        )
        with self.assertRaises(OAuthScopeDeniedError):
            policy.authorize(
                capability_id="menu.search_items",
                granted_scopes=frozenset(),
            )
        with self.assertRaises(OAuthScopeDeniedError):
            policy.authorize(
                capability_id="unknown.capability",
                granted_scopes=frozenset({"*"}),
            )
