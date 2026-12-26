from unittest import TestCase

from mcp_sdk_spike.business_onboarding_composition import (
    BUSINESS_ONBOARDING_PUBLICATION_ALLOWLIST,
    build_business_onboarding_oauth_scope_policy,
)
from mcp_sdk_spike.token_validation_contract import OAuthScopeDeniedError


class BusinessOnboardingOAuthCompositionTests(TestCase):
    def test_publication_allowlist_is_exact_and_versioned(self):
        self.assertEqual(
            BUSINESS_ONBOARDING_PUBLICATION_ALLOWLIST,
            {"businesses.create": ("businesses.create", "1.0.0")},
        )

    def test_business_creation_requires_its_dedicated_oauth_scope(self):
        policy = build_business_onboarding_oauth_scope_policy()
        policy.authorize(
            capability_id="businesses.create",
            granted_scopes=frozenset({"business:create"}),
        )
        with self.assertRaises(OAuthScopeDeniedError):
            policy.authorize(
                capability_id="businesses.create",
                granted_scopes=frozenset({"invitation:write"}),
            )
