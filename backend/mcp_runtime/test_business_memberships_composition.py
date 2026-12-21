from unittest import TestCase

from mcp_runtime.business_memberships_composition import (
    BUSINESS_MEMBERSHIPS_PUBLICATION_ALLOWLIST,
    build_business_memberships_oauth_scope_policy,
)
from mcp_runtime.token_validation_contract import OAuthScopeDeniedError


class BusinessMembershipsOAuthCompositionTests(TestCase):
    def test_publication_allowlist_is_exact_and_versioned(self):
        self.assertEqual(
            BUSINESS_MEMBERSHIPS_PUBLICATION_ALLOWLIST,
            {"businesses.list_mine": ("businesses.list_mine", "1.0.0")},
        )

    def test_business_membership_discovery_requires_member_read_scope(self):
        policy = build_business_memberships_oauth_scope_policy()
        policy.authorize(
            capability_id="businesses.list_mine",
            granted_scopes=frozenset({"eathub:mcp:read"}),
        )
        for scope in ("business:create", "business:profile:update", "eathub:mcp:write"):
            with self.subTest(scope=scope), self.assertRaises(OAuthScopeDeniedError):
                policy.authorize(
                    capability_id="businesses.list_mine",
                    granted_scopes=frozenset({scope}),
                )

    def test_unrelated_capabilities_are_not_authorized_by_this_policy(self):
        policy = build_business_memberships_oauth_scope_policy()
        with self.assertRaises(OAuthScopeDeniedError):
            policy.authorize(
                capability_id="businesses.update_profile",
                granted_scopes=frozenset({"eathub:mcp:read"}),
            )
