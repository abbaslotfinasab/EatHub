from unittest import TestCase

from mcp_runtime.business_currency_update_composition import (
    BUSINESS_CURRENCY_UPDATE_PUBLICATION_ALLOWLIST,
    build_business_currency_update_oauth_scope_policy,
)
from mcp_runtime.token_validation_contract import OAuthScopeDeniedError


class BusinessCurrencyUpdateCompositionTests(TestCase):
    def test_publication_allowlist_is_exact_and_versioned(self):
        self.assertEqual(
            BUSINESS_CURRENCY_UPDATE_PUBLICATION_ALLOWLIST,
            {"businesses.update_currency": ("businesses.update_currency", "1.0.0")},
        )

    def test_currency_mutation_requires_existing_business_profile_write_scope(self):
        policy = build_business_currency_update_oauth_scope_policy()
        policy.authorize(
            capability_id="businesses.update_currency",
            granted_scopes=frozenset({"business:profile:update"}),
        )
        with self.assertRaises(OAuthScopeDeniedError):
            policy.authorize(
                capability_id="businesses.update_currency",
                granted_scopes=frozenset({"eathub:mcp:read"}),
            )
