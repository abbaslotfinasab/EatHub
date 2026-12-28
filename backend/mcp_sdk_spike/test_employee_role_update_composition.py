from unittest import TestCase
from accounts.capabilities.employee_role_update import VERSION
from mcp_sdk_spike.employee_role_update_composition import (
    EMPLOYEE_ROLE_UPDATE_PUBLICATION_ALLOWLIST,
    build_employee_role_update_mcp_capability_adapter,
    build_employee_role_update_oauth_scope_policy,
)
from mcp_sdk_spike.token_validation_contract import OAuthScopeDeniedError


class EmployeeRoleUpdateCompositionTests(TestCase):
    def test_exact_publication_allowlist(self):
        self.assertEqual(EMPLOYEE_ROLE_UPDATE_PUBLICATION_ALLOWLIST, {"employees.update_role": ("employees.update_role", VERSION)})

    def test_dedicated_oauth_scope(self):
        policy = build_employee_role_update_oauth_scope_policy()
        policy.authorize(capability_id="employees.update_role", granted_scopes=frozenset({"employees:role:update"}))
        with self.assertRaises(OAuthScopeDeniedError):
            policy.authorize(capability_id="employees.update_role", granted_scopes=frozenset({"eathub:mcp:read"}))

    def test_confirmation_and_rate_limiter_are_required(self):
        with self.assertRaises(ValueError):
            build_employee_role_update_mcp_capability_adapter(
                token_validator=object(), principal_resolver=object(), expected_issuer="https://issuer.example",
                expected_audience="https://resource.example", allowed_client_ids=frozenset({"client"}),
                confirmation_coordinator=None, rate_limiter=object(),
            )
