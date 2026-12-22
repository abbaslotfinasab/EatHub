from unittest import TestCase

from mcp_runtime.employee_deactivation_composition import (
    EMPLOYEE_DEACTIVATION_PUBLICATION_ALLOWLIST,
    build_employee_deactivation_oauth_scope_policy,
)
from mcp_runtime.token_validation_contract import OAuthScopeDeniedError


class EmployeeDeactivationCompositionTests(TestCase):
    def test_exact_publication_allowlist(self):
        self.assertEqual(EMPLOYEE_DEACTIVATION_PUBLICATION_ALLOWLIST, {
            "employees.deactivate": ("employees.deactivate", "1.0.0"),
        })

    def test_dedicated_oauth_scope_is_separate_from_owner_rbac(self):
        policy = build_employee_deactivation_oauth_scope_policy()
        policy.authorize(
            capability_id="employees.deactivate",
            granted_scopes=frozenset({"employees:deactivate"}),
        )
        with self.assertRaises(OAuthScopeDeniedError):
            policy.authorize(
                capability_id="employees.deactivate",
                granted_scopes=frozenset({"eathub:mcp:read"}),
            )
        with self.assertRaises(OAuthScopeDeniedError):
            policy.authorize(
                capability_id="employees.update_role",
                granted_scopes=frozenset({"employees:deactivate"}),
            )
