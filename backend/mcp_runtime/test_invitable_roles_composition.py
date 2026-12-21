from unittest import TestCase

from mcp_runtime.invitable_roles_composition import (
    INVITABLE_ROLES_PUBLICATION_ALLOWLIST,
    build_invitable_roles_oauth_scope_policy,
)
from mcp_runtime.token_validation_contract import OAuthScopeDeniedError


class InvitableRolesCompositionTests(TestCase):
    def test_exact_publication_allowlist(self):
        self.assertEqual(INVITABLE_ROLES_PUBLICATION_ALLOWLIST, {
            "businesses.list_invitable_roles": (
                "businesses.list_invitable_roles", "1.0.0"
            ),
        })

    def test_read_scope_is_separate_from_owner_rbac(self):
        policy = build_invitable_roles_oauth_scope_policy()
        policy.authorize(
            capability_id="businesses.list_invitable_roles",
            granted_scopes=frozenset({"eathub:mcp:read"}),
        )
        with self.assertRaises(OAuthScopeDeniedError):
            policy.authorize(
                capability_id="businesses.list_invitable_roles",
                granted_scopes=frozenset(),
            )
        with self.assertRaises(OAuthScopeDeniedError):
            policy.authorize(
                capability_id="businesses.update_profile",
                granted_scopes=frozenset({"eathub:mcp:read"}),
            )
