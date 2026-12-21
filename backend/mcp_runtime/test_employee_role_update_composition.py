from unittest import TestCase

from mcp_runtime.employee_role_update_composition import (
    EMPLOYEE_ROLE_UPDATE_PUBLICATION_ALLOWLIST,
    build_employee_role_update_oauth_scope_policy,
)
from mcp_runtime.token_validation_contract import OAuthScopeDeniedError


class EmployeeRoleUpdateCompositionTests(TestCase):
    def test_exact_publication_allowlist(self):
        self.assertEqual(EMPLOYEE_ROLE_UPDATE_PUBLICATION_ALLOWLIST, {
            "employees.update_role": ("employees.update_role", "1.0.0"),
        })

    def test_dedicated_oauth_scope_is_separate_from_owner_rbac(self):
        policy = build_employee_role_update_oauth_scope_policy()
        policy.authorize(
            capability_id="employees.update_role",
            granted_scopes=frozenset({"employees:role:update"}),
        )
        with self.assertRaises(OAuthScopeDeniedError):
            policy.authorize(
                capability_id="employees.update_role",
                granted_scopes=frozenset({"eathub:mcp:read"}),
            )
        with self.assertRaises(OAuthScopeDeniedError):
            policy.authorize(
                capability_id="businesses.update_profile",
                granted_scopes=frozenset({"employees:role:update"}),
            )
