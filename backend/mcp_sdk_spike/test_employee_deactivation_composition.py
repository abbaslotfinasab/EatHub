from unittest import TestCase

from mcp_sdk_spike.employee_deactivation_composition import (
    EMPLOYEE_DEACTIVATION_PUBLICATION_ALLOWLIST,
    build_employee_deactivation_mcp_capability_adapter,
    build_employee_deactivation_oauth_scope_policy,
)


class EmployeeDeactivationMcpCompositionTests(TestCase):
    def test_scope_and_publication_are_exact_and_versioned(self):
        self.assertEqual(EMPLOYEE_DEACTIVATION_PUBLICATION_ALLOWLIST, {
            "employees.deactivate": ("employees.deactivate", "1.0.0"),
        })
        policy = build_employee_deactivation_oauth_scope_policy()
        self.assertEqual(
            policy.required_scopes_for("employees.deactivate"),
            frozenset({"employees:deactivate"}),
        )

    def test_requires_explicit_confirmation_and_rate_limiter(self):
        kwargs = dict(
            token_validator=object(), principal_resolver=object(),
            expected_issuer="https://issuer.example.test",
            expected_audience="https://api.example.test",
            allowed_client_ids=frozenset({"client-1"}),
            confirmation_coordinator=None, rate_limiter=object(),
        )
        with self.assertRaises(ValueError):
            build_employee_deactivation_mcp_capability_adapter(**kwargs)
        kwargs["confirmation_coordinator"] = object()
        kwargs["rate_limiter"] = None
        with self.assertRaises(ValueError):
            build_employee_deactivation_mcp_capability_adapter(**kwargs)
