"""Security contract tests for MCP principal and tenant context resolution."""
import unittest
from dataclasses import replace

from accounts.application.tenant_context import (
    BusinessAccessDeniedError,
)
from accounts.application.tenant_context_read_model import (
    BusinessTenantSummary,
    MembershipTenantSummary,
)
from mcp_sdk_spike.principal_context import (
    McpPrincipalContextResolver,
    VerifiedExternalPrincipal,
)


class IdentityUsers:
    def __init__(self, user_id=41):
        self.user_id = user_id
        self.calls = []

    def resolve_active_user_id(self, *, issuer, subject):
        self.calls.append((issuer, subject))
        return self.user_id


class Users:
    def __init__(self, active=True):
        self.active = active

    def is_active(self, *, user_id):
        return self.active


class Tenants:
    def __init__(self, permissions=("orders.read",), error=None):
        self.permissions = permissions
        self.error = error
        self.calls = []

    def resolve(self, *, user_id, business_id):
        self.calls.append((user_id, business_id))
        if self.error:
            raise self.error
        business = BusinessTenantSummary(
            id=7, name="Restaurant", slug="restaurant", logo_url=None,
            number=None, address="", inventory_enabled=False,
        )
        membership = MembershipTenantSummary(
            id=9, business_id=7, role_id=3, role_code="manager",
            business=business,
        )
        return type("Tenant", (), {
            "user_id": user_id, "business_id": 7, "permissions": self.permissions,
            "business": business, "membership": membership,
        })()


class McpPrincipalContextResolverTests(unittest.TestCase):
    def setUp(self):
        self.identities = IdentityUsers()
        self.users = Users()
        self.tenants = Tenants()
        self.resolver = McpPrincipalContextResolver(
            expected_issuer="https://id.example.test",
            expected_audience="https://api.eathub.test",
            identity_users=self.identities,
            users=self.users,
            tenants=self.tenants,
        )
        self.principal = VerifiedExternalPrincipal(
            issuer="https://id.example.test",
            subject="opaque-provider-subject",
            audience="https://api.eathub.test",
            client_id="chat-client",
            oauth_scopes=frozenset({"mcp:tools"}),
        )

    def resolve(self, **overrides):
        values = {
            "principal": self.principal,
            "business_selector": "7",
            "request_id": "req-1",
            "correlation_id": "corr-1",
            "disclosure_purpose": "restaurant_operations",
        }
        values.update(overrides)
        return self.resolver.resolve(**values)

    def test_resolves_provider_subject_then_live_membership(self):
        result = self.resolve()
        self.assertEqual(self.identities.calls, [
            ("https://id.example.test", "opaque-provider-subject")
        ])
        self.assertEqual(self.tenants.calls, [(41, "7")])
        self.assertEqual(result.execution.actor.actor_id, "41")
        self.assertEqual(result.execution.actor.permissions, frozenset({"orders.read"}))
        self.assertEqual(result.execution.tenant.business_id, "7")
        self.assertEqual(result.client_id, "chat-client")
        self.assertEqual(result.oauth_scopes, frozenset({"mcp:tools"}))

    def test_rejects_wrong_issuer_or_audience_before_identity_lookup(self):
        for principal in (
            replace(self.principal, issuer="https://attacker.example"),
            replace(self.principal, audience="https://other-api.example"),
        ):
            with self.subTest(principal=principal):
                with self.assertRaises(PermissionError):
                    self.resolve(principal=principal)
        self.assertEqual(self.identities.calls, [])

    def test_rejects_unmapped_or_inactive_user(self):
        self.identities.user_id = None
        with self.assertRaises(PermissionError):
            self.resolve()
        self.identities.user_id = 41
        self.users.active = False
        with self.assertRaises(PermissionError):
            self.resolve()
        self.assertEqual(self.tenants.calls, [])

    def test_business_selector_is_not_authority(self):
        self.tenants.error = BusinessAccessDeniedError()
        with self.assertRaises(PermissionError):
            self.resolve(business_selector="999")
        self.assertEqual(self.tenants.calls, [(41, "999")])

    def test_missing_business_context_resolves_identity_only(self):
        result = self.resolve(business_selector=None)
        self.assertEqual(self.identities.calls, [
            ("https://id.example.test", "opaque-provider-subject")
        ])
        self.assertEqual(self.tenants.calls, [])
        self.assertEqual(result.execution.actor.actor_id, "41")
        self.assertEqual(result.execution.actor.permissions, frozenset())
        self.assertIsNone(result.execution.tenant.business_id)

    def test_empty_business_selector_is_rejected(self):
        with self.assertRaises(PermissionError):
            self.resolve(business_selector="")
        self.assertEqual(self.tenants.calls, [])

    def test_missing_trusted_request_metadata_is_rejected(self):
        with self.assertRaises(PermissionError):
            self.resolve(request_id="")
        self.assertEqual(self.tenants.calls, [])


if __name__ == "__main__":
    unittest.main()
