"""The Django MCP adapter composition must always wire the guest lifecycle guard."""
from datetime import datetime, timedelta, timezone
from django.test import SimpleTestCase

from capabilities.registry import CapabilityRegistry
from mcp_sdk_spike.django_adapter_composition import (
    build_django_mcp_capability_adapter,
)
from mcp_sdk_spike.token_validation_contract import (
    OAuthScopePolicy,
    TokenPrincipalKind,
    ValidatedAccessToken,
)
from table_context.infrastructure.guest_invocation_guard import (
    DjangoGuestTableSessionInvocationGuard,
)


class TokenValidator:
    def validate_access_token(self, **_kwargs):
        now = datetime.now(timezone.utc)
        return ValidatedAccessToken(
            issuer="https://identity.example.test",
            subject="guest-subject",
            audience="https://api.eathub.example",
            client_id="mcp-client",
            principal_kind=TokenPrincipalKind.ANONYMOUS_CUSTOMER,
            scopes=frozenset(),
            issued_at=now,
            expires_at=now + timedelta(minutes=5),
            table_session_id="1",
        )


class MemberResolver:
    def resolve(self, **_kwargs):
        raise AssertionError("Guest composition must not resolve member identity.")


class RateLimiter:
    def check(self, **_kwargs):
        return None


class DjangoMcpAdapterCompositionTests(SimpleTestCase):
    def test_composition_wires_lifecycle_guard_and_durable_adapters(self):
        adapter = build_django_mcp_capability_adapter(
            registry=CapabilityRegistry(),
            token_validator=TokenValidator(),
            principal_resolver=MemberResolver(),
            expected_issuer="https://identity.example.test",
            expected_audience="https://api.eathub.example",
            allowed_client_ids=frozenset({"mcp-client"}),
            disclosure_purpose="restaurant_service",
            oauth_scope_policy=OAuthScopePolicy(()),
            publication_allowlist={},
            rate_limiter=RateLimiter(),
        )

        dispatcher = adapter._dispatcher
        self.assertIsInstance(
            dispatcher._guest_invocation_guard,
            DjangoGuestTableSessionInvocationGuard,
        )
        self.assertIsNotNone(dispatcher._audit_sink)
        self.assertIsNotNone(dispatcher._idempotency_store)
        self.assertIsNotNone(dispatcher._rate_limiter)
