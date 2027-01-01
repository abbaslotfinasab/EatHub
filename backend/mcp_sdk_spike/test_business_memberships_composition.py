from unittest import TestCase

from accounts.capabilities.business_memberships import VERSION
from capabilities.types import CapabilityError
from mcp_sdk_spike.business_memberships_composition import (
    BUSINESS_MEMBERSHIPS_PUBLICATION_ALLOWLIST,
    build_business_memberships_mcp_capability_adapter,
    build_business_memberships_oauth_scope_policy,
)
from mcp_sdk_spike.token_validation_contract import OAuthScopeDeniedError


class BusinessMembershipsMcpCompositionTests(TestCase):
    def test_publication_allowlist_is_exact_and_versioned(self):
        self.assertEqual(BUSINESS_MEMBERSHIPS_PUBLICATION_ALLOWLIST,
                         {"businesses.list_mine": ("businesses.list_mine", VERSION)})

    def test_discovery_requires_member_read_scope(self):
        policy = build_business_memberships_oauth_scope_policy()
        policy.authorize(capability_id="businesses.list_mine",
                         granted_scopes=frozenset({"eathub:mcp:read"}))
        for scope in ("business:create", "business:profile:update", "eathub:mcp:write"):
            with self.subTest(scope=scope), self.assertRaises(OAuthScopeDeniedError):
                policy.authorize(capability_id="businesses.list_mine",
                                 granted_scopes=frozenset({scope}))

    def test_policy_does_not_authorize_unrelated_capabilities(self):
        with self.assertRaises(OAuthScopeDeniedError):
            build_business_memberships_oauth_scope_policy().authorize(
                capability_id="businesses.update_profile",
                granted_scopes=frozenset({"eathub:mcp:read"}),
            )

    def test_factory_requires_explicit_rate_limiter(self):
        args = dict(token_validator=object(), principal_resolver=object(),
                    expected_issuer="https://auth.example", expected_audience="https://mcp.example",
                    allowed_client_ids=frozenset({"client"}), rate_limiter=None)
        with self.assertRaises(ValueError):
            build_business_memberships_mcp_capability_adapter(**args)
