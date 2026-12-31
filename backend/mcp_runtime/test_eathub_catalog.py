from unittest import TestCase

from capabilities.types import Availability
from mcp_runtime.eathub_catalog import build_eathub_mcp_catalog


class EatHubUnifiedMcpCatalogTests(TestCase):
    def setUp(self):
        self.catalog = build_eathub_mcp_catalog()

    def test_all_implemented_domains_share_one_registry_and_publication_map(self):
        definitions = {
            (item.capability_id, item.version): item
            for item in self.catalog.registry.definitions()
        }
        published = dict(self.catalog.publication_allowlist)

        self.assertEqual(len(published), 22)
        self.assertEqual(set(published), {
            "businesses.create",
            "businesses.get_profile",
            "invitations.list_mine",
            "invitations.accept",
            "invitations.decline",
            "invitations.create",
            "invitations.revoke",
            "orders.list",
            "orders.get",
            "menu.search_items",
            "menus.create", "menus.update", "menus.delete",
            "menus.create_item", "menus.update_item", "menus.delete_item",
            "orders.create_for_business", "orders.update",
            "orders.record_actual_consumption", "orders.record_payment",
            "orders.cancel", "orders.refund",
        })
        for tool_name, capability_ref in published.items():
            definition = definitions[capability_ref]
            self.assertEqual(tool_name, definition.capability_id)
            self.assertIn(definition.availability, {Availability.IMPLEMENTED, Availability.CONFIRMATION_ONLY})
            if definition.availability == Availability.CONFIRMATION_ONLY:
                self.assertIsNotNone(definition.preflight_handler)
                self.assertEqual(definition.confirmation.value, "explicit_user")
                self.assertEqual(definition.effect.value, "write")

    def test_each_published_capability_has_exact_scope_and_trust_domain(self):
        expected_purposes = {
            "businesses.create": "business_onboarding",
            "businesses.get_profile": "business_profile_management",
            "invitations.list_mine": "account_access_management",
            "invitations.accept": "account_access_management",
            "invitations.decline": "account_access_management",
            "invitations.create": "account_access_management",
            "invitations.revoke": "account_access_management",
            "orders.list": "restaurant_order_management",
            "orders.get": "restaurant_order_management",
            "menu.search_items": "customer_menu_browsing",
            "menus.create": "business_menu_management",
            "menus.update": "business_menu_management",
            "menus.delete": "business_menu_management",
            "menus.create_item": "business_menu_management",
            "menus.update_item": "business_menu_management",
            "menus.delete_item": "business_menu_management",
            "orders.create_for_business": "restaurant_order_management",
            "orders.update": "restaurant_order_management",
            "orders.record_actual_consumption": "restaurant_order_management",
            "orders.record_payment": "restaurant_order_management",
            "orders.cancel": "restaurant_order_management",
            "orders.refund": "restaurant_order_management",
        }
        expected_scopes = {
            "businesses.create": frozenset({"business:create"}),
            "businesses.get_profile": frozenset({"eathub:mcp:read"}),
            "invitations.list_mine": frozenset({"invitation:read"}),
            "invitations.accept": frozenset({"invitation:write"}),
            "invitations.decline": frozenset({"invitation:write"}),
            "invitations.create": frozenset({"invitation:write"}),
            "invitations.revoke": frozenset({"invitation:write"}),
            "orders.list": frozenset({"eathub:orders:read"}),
            "orders.get": frozenset({"eathub:orders:read"}),
            "menu.search_items": frozenset({"eathub:menu:search"}),
            "menus.create": frozenset({"eathub:menu:write"}),
            "menus.update": frozenset({"eathub:menu:write"}),
            "menus.delete": frozenset({"eathub:menu:write"}),
            "menus.create_item": frozenset({"eathub:menu:write"}),
            "menus.update_item": frozenset({"eathub:menu:write"}),
            "menus.delete_item": frozenset({"eathub:menu:write"}),
            "orders.create_for_business": frozenset({"eathub:orders:write"}),
            "orders.update": frozenset({"eathub:orders:write"}),
            "orders.record_actual_consumption": frozenset({"eathub:orders:write"}),
            "orders.record_payment": frozenset({"eathub:orders:write", "eathub:payments:write"}),
            "orders.cancel": frozenset({"eathub:orders:write"}),
            "orders.refund": frozenset({"eathub:payments:write"}),
        }
        for tool_name, (capability_id, version) in self.catalog.publication_allowlist.items():
            descriptor = self.catalog.trust_domain_registry.resolve(capability_id, version)
            self.assertEqual(descriptor.disclosure_purpose, expected_purposes[tool_name])
            self.assertEqual(
                descriptor.allowed_actor_types,
                self.catalog.registry.resolve(capability_id, version).allowed_actor_types,
            )
            self.assertEqual(
                descriptor.tenant_mode,
                self.catalog.registry.resolve(capability_id, version).tenant_mode,
            )
            self.assertEqual(
                self.catalog.oauth_scope_policy._requirements[tool_name],
                expected_scopes[tool_name],
            )

    def test_trust_domains_cover_exactly_the_published_contracts(self):
        expected = frozenset(self.catalog.publication_allowlist.values())
        self.assertEqual(self.catalog.trust_domain_registry.keys(), expected)
