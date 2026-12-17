from datetime import datetime, timedelta, timezone
from unittest import TestCase
from unittest.mock import Mock

from mcp_runtime.oauth_context_authenticator import OAuthMcpContextAuthenticator
from mcp_runtime.principal_context import (
    McpPrincipalContextResolver,
    VerifiedExternalPrincipal,
)
from mcp_runtime.token_contract import TokenPrincipalKind, ValidatedAccessToken


ISSUER = "https://auth.example.test/o"
AUDIENCE = "https://mcp.example.test"


class FakeIdentityUsers:
    def __init__(self, user_id=41):
        self.user_id = user_id
        self.calls = []

    def resolve_active_user_id(self, *, issuer, subject):
        self.calls.append((issuer, subject))
        return self.user_id


class FakeUsers:
    def is_active(self, *, user_id):
        return user_id == 41


class FakeTenants:
    def __init__(self):
        self.calls = []

    def resolve(self, *, user_id, business_id):
        self.calls.append((user_id, business_id))
        return Mock(business_id=business_id, permissions={"orders.read"})


def principal():
    return VerifiedExternalPrincipal(
        issuer=ISSUER,
        subject="opaque-provider-subject",
        audience=AUDIENCE,
        client_id="registered-client",
        oauth_scopes=frozenset({"invitation:read"}),
    )


class AccountOnlyPrincipalContextTests(TestCase):
    def setUp(self):
        self.identities = FakeIdentityUsers()
        self.tenants = FakeTenants()
        self.resolver = McpPrincipalContextResolver(
            expected_issuer=ISSUER,
            expected_audience=AUDIENCE,
            identity_users=self.identities,
            users=FakeUsers(),
            tenants=self.tenants,
        )

    def resolve(self, business_selector=None):
        return self.resolver.resolve(
            principal=principal(),
            business_selector=business_selector,
            request_id="request-1",
            correlation_id="correlation-1",
            disclosure_purpose="account_invitation_management",
        )

    def test_missing_business_selector_resolves_account_only_context(self):
        result = self.resolve()
        self.assertEqual(self.identities.calls, [(ISSUER, "opaque-provider-subject")])
        self.assertEqual(self.tenants.calls, [])
        self.assertEqual(result.execution.actor.actor_id, "41")
        self.assertEqual(result.execution.actor.permissions, frozenset())
        self.assertIsNone(result.execution.tenant.business_id)

    def test_empty_business_selector_is_rejected_without_tenant_lookup(self):
        with self.assertRaises(PermissionError):
            self.resolve("")
        self.assertEqual(self.tenants.calls, [])

    def test_business_selector_still_requires_live_tenant_resolution(self):
        result = self.resolve("business-9")
        self.assertEqual(self.tenants.calls, [(41, "business-9")])
        self.assertEqual(result.execution.actor.permissions, frozenset({"orders.read"}))
        self.assertEqual(result.execution.tenant.business_id, "business-9")


class FakeTokenValidator:
    def __init__(self):
        now = datetime.now(timezone.utc)
        self.token = ValidatedAccessToken(
            issuer=ISSUER,
            subject="opaque-provider-subject",
            audience=AUDIENCE,
            client_id="registered-client",
            principal_kind=TokenPrincipalKind.RESTAURANT_MEMBER,
            table_session_id=None,
            scopes=frozenset({"invitation:read"}),
            issued_at=now,
            expires_at=now + timedelta(hours=1),
            token_id="token-1",
            key_id="key-1",
        )

    def validate_access_token(self, **kwargs):
        return self.token


class AccountOnlyAuthenticationTests(TestCase):
    def test_member_authentication_passes_absent_business_selector_to_resolver(self):
        resolver = Mock()
        resolved_context = Mock()
        resolver.resolve.return_value = resolved_context
        authenticator = OAuthMcpContextAuthenticator(
            token_validator=FakeTokenValidator(),
            principal_resolver=resolver,
            expected_issuer=ISSUER,
            expected_audience=AUDIENCE,
            allowed_client_ids=frozenset({"registered-client"}),
        )

        result = authenticator.authenticate(
            bearer_token="opaque-bearer",
            business_selector=None,
            request_id="request-1",
            correlation_id="correlation-1",
            disclosure_purpose="account_invitation_management",
        )

        self.assertIs(result.context, resolved_context)
        self.assertIsNone(resolver.resolve.call_args.kwargs["business_selector"])
