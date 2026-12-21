from unittest import TestCase

from mcp_runtime.invitable_roles_composition import (
    INVITABLE_ROLES_PUBLICATION_ALLOWLIST,
    build_invitable_roles_oauth_scope_policy,
)


class InvitableRolesCompositionTests(TestCase):
    def test_exact_publication_allowlist(self):
        self.assertEqual(INVITABLE_ROLES_PUBLICATION_ALLOWLIST, {
            "businesses.list_invitable_roles": (
                "businesses.list_invitable_roles", "1.0.0"
            ),
        })

    def test_read_scope_is_separate_from_owner_rbac(self):
        policy = build_invitable_roles_oauth_scope_policy()
        requirement = policy.requirements[0]
        self.assertEqual(
            requirement.capability_id, "businesses.list_invitable_roles"
        )
        self.assertEqual(requirement.required_scopes, frozenset({"eathub:mcp:read"}))
