from unittest import TestCase

from accounts.capabilities.invitable_roles import VERSION
from mcp_sdk_spike.invitable_roles_composition import (
    INVITABLE_ROLES_PUBLICATION_ALLOWLIST, build_invitable_roles_mcp_capability_adapter,
    build_invitable_roles_oauth_scope_policy,
)
from mcp_sdk_spike.token_validation_contract import OAuthScopeDeniedError


class InvitableRolesCompositionTests(TestCase):
    def test_exact_versioned_publication_allowlist(self):
        self.assertEqual(INVITABLE_ROLES_PUBLICATION_ALLOWLIST, {
            "businesses.list_invitable_roles": ("businesses.list_invitable_roles", VERSION),
        })

    def test_read_scope_is_separate_from_eathub_owner_rbac(self):
        policy = build_invitable_roles_oauth_scope_policy()
        policy.authorize(capability_id="businesses.list_invitable_roles", granted_scopes=frozenset({"eathub:mcp:read"}))
        with self.assertRaises(OAuthScopeDeniedError):
            policy.authorize(capability_id="businesses.list_invitable_roles", granted_scopes=frozenset())
        with self.assertRaises(OAuthScopeDeniedError):
            policy.authorize(capability_id="businesses.update_profile", granted_scopes=frozenset({"eathub:mcp:read"}))

    def test_factory_requires_explicit_rate_limiter(self):
        with self.assertRaises(ValueError):
            build_invitable_roles_mcp_capability_adapter(
                token_validator=object(), principal_resolver=object(), expected_issuer="https://issuer.example",
                expected_audience="https://resource.example", allowed_client_ids=frozenset({"client"}), rate_limiter=None,
            )
