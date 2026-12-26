from unittest import TestCase

from mcp_sdk_spike.business_profile_composition import (
    BUSINESS_PROFILE_PUBLICATION_ALLOWLIST,
    build_business_profile_oauth_scope_policy,
)
from mcp_sdk_spike.token_validation_contract import OAuthScopeDeniedError


class BusinessProfileOAuthCompositionTests(TestCase):
    def test_publication_allowlist_is_exact_and_versioned(self):
        self.assertEqual(
            BUSINESS_PROFILE_PUBLICATION_ALLOWLIST,
            {"businesses.get_profile": ("businesses.get_profile", "1.0.0")},
        )

    def test_profile_read_uses_current_member_issuer_scope(self):
        policy = build_business_profile_oauth_scope_policy()
        policy.authorize(
            capability_id="businesses.get_profile",
            granted_scopes=frozenset({"eathub:mcp:read"}),
        )
        for other_scope in ("business:create", "eathub:mcp:write"):
            with self.subTest(scope=other_scope):
                with self.assertRaises(OAuthScopeDeniedError):
                    policy.authorize(
                        capability_id="businesses.get_profile",
                        granted_scopes=frozenset({other_scope}),
                    )
