from unittest import TestCase

from accounts.capabilities.business_employees import VERSION
from mcp_sdk_spike.business_employees_composition import (
    BUSINESS_EMPLOYEES_PUBLICATION_ALLOWLIST,
    build_business_employees_mcp_capability_adapter,
    build_business_employees_oauth_scope_policy,
)
from mcp_sdk_spike.token_validation_contract import OAuthScopeDeniedError


class BusinessEmployeesCompositionTests(TestCase):
    def test_exact_versioned_publication_allowlist(self):
        self.assertEqual(BUSINESS_EMPLOYEES_PUBLICATION_ALLOWLIST, {
            "employees.list": ("employees.list", VERSION),
        })

    def test_read_scope_is_separate_from_eathub_rbac(self):
        policy = build_business_employees_oauth_scope_policy()
        policy.authorize(
            capability_id="employees.list",
            granted_scopes=frozenset({"eathub:mcp:read"}),
        )
        with self.assertRaises(OAuthScopeDeniedError):
            policy.authorize(capability_id="employees.list", granted_scopes=frozenset())
        with self.assertRaises(OAuthScopeDeniedError):
            policy.authorize(
                capability_id="businesses.list_invitable_roles",
                granted_scopes=frozenset({"eathub:mcp:read"}),
            )

    def test_factory_requires_explicit_rate_limiter(self):
        with self.assertRaises(ValueError):
            build_business_employees_mcp_capability_adapter(
                token_validator=object(),
                principal_resolver=object(),
                expected_issuer="https://issuer.example",
                expected_audience="https://resource.example",
                allowed_client_ids=frozenset({"client"}),
                rate_limiter=None,
            )
