from unittest import TestCase

from mcp_runtime.business_profile_update_composition import (
    BUSINESS_PROFILE_UPDATE_PUBLICATION_ALLOWLIST,
    build_business_profile_update_oauth_scope_policy,
)
from mcp_runtime.token_validation_contract import OAuthScopeDeniedError


class BusinessProfileUpdateOAuthCompositionTests(TestCase):
    def test_publication_allowlist_is_exact_and_versioned(self):
        self.assertEqual(
            BUSINESS_PROFILE_UPDATE_PUBLICATION_ALLOWLIST,
            {"businesses.update_profile": ("businesses.update_profile", "1.0.0")},
        )

    def test_profile_update_requires_its_granular_oauth_scope(self):
        policy = build_business_profile_update_oauth_scope_policy()
        policy.authorize(
            capability_id="businesses.update_profile",
            granted_scopes=frozenset({"business:profile:update"}),
        )
        for scope in ("eathub:mcp:read", "business:create", "eathub:mcp:write"):
            with self.subTest(scope=scope), self.assertRaises(OAuthScopeDeniedError):
                policy.authorize(
                    capability_id="businesses.update_profile",
                    granted_scopes=frozenset({scope}),
                )

    def test_unrelated_capabilities_are_not_authorized_by_this_policy(self):
        policy = build_business_profile_update_oauth_scope_policy()
        with self.assertRaises(OAuthScopeDeniedError):
            policy.authorize(
                capability_id="businesses.get_profile",
                granted_scopes=frozenset({"business:profile:update"}),
            )
