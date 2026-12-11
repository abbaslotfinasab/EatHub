"""Tests for composing OAuth validation with EatHub principal resolution."""
import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from mcp_sdk_spike.oauth_context_authenticator import OAuthMcpContextAuthenticator
from mcp_sdk_spike.token_validation_contract import (
    AccessTokenValidationError,
    TokenPrincipalKind,
    ValidatedAccessToken,
)


class FakeTokenValidator:
    def __init__(self, token=None, error=None):
        self.token = token
        self.error = error
        self.calls = []

    def validate_access_token(self, *, bearer_token, expected_issuer, expected_audience):
        self.calls.append((bearer_token, expected_issuer, expected_audience))
        if self.error:
            raise self.error
        return self.token


class FakePrincipalResolver:
    def __init__(self):
        self.calls = []

    def resolve(self, **kwargs):
        self.calls.append(kwargs)
        return SimpleNamespace(
            execution=SimpleNamespace(channel="mcp"),
            client_id=kwargs["principal"].client_id,
            oauth_scopes=kwargs["principal"].oauth_scopes,
        )


class FakeGuestContextResolver:
    def __init__(self):
        self.calls = []

    def resolve(self, **kwargs):
        self.calls.append(kwargs)
        return SimpleNamespace(
            execution=SimpleNamespace(channel="mcp", actor_type="anonymous_customer"),
            client_id=kwargs["token"].client_id,
            oauth_scopes=kwargs["token"].scopes,
        )


class OAuthMcpContextAuthenticatorTests(unittest.TestCase):
    def setUp(self):
        now = datetime(2026, 12, 7, 12, 0, tzinfo=timezone.utc)
        self.now = now
        self.validated = ValidatedAccessToken(
            issuer="https://identity.example.test",
            subject="opaque-subject",
            audience="https://api.eathub.example",
            client_id="mcp-client",
            principal_kind=TokenPrincipalKind.RESTAURANT_MEMBER,
            scopes=frozenset({"menu:read"}),
            issued_at=now,
            expires_at=now + timedelta(minutes=5),
        )
        self.validator = FakeTokenValidator(token=self.validated)
        self.principal_resolver = FakePrincipalResolver()
        self.authenticator = OAuthMcpContextAuthenticator(
            token_validator=self.validator,
            principal_resolver=self.principal_resolver,
            expected_issuer="https://identity.example.test",
            expected_audience="https://api.eathub.example",
            allowed_client_ids=frozenset({"mcp-client"}),
        )

    def authenticate(self, **overrides):
        values = {
            "bearer_token": "opaque-bearer-token",
            "business_selector": "business-7",
            "request_id": "request-1",
            "correlation_id": "correlation-1",
            "disclosure_purpose": "restaurant_operations",
        }
        values.update(overrides)
        return self.authenticator.authenticate(**values)

    def test_validates_token_before_resolving_canonical_user_and_tenant(self):
        result = self.authenticate()
        self.assertEqual(
            self.validator.calls,
            [(
                "opaque-bearer-token",
                "https://identity.example.test",
                "https://api.eathub.example",
            )],
        )
        call = self.principal_resolver.calls[0]
        self.assertEqual(call["principal"].issuer, self.validated.issuer)
        self.assertEqual(call["principal"].subject, self.validated.subject)
        self.assertEqual(call["principal"].oauth_scopes, frozenset({"menu:read"}))
        self.assertEqual(call["business_selector"], "business-7")
        self.assertEqual(result.context.client_id, "mcp-client")
        self.assertEqual(result.context.oauth_scopes, frozenset({"menu:read"}))
        self.assertEqual(result.token_expires_at, self.validated.expires_at)

    def test_rejects_missing_bearer_token_before_validator_call(self):
        with self.assertRaises(PermissionError):
            self.authenticate(bearer_token=" ")
        self.assertEqual(self.validator.calls, [])
        self.assertEqual(self.principal_resolver.calls, [])

    def test_rejects_untyped_validator_projection_before_identity_lookup(self):
        self.validator.token = SimpleNamespace(
            issuer="https://identity.example.test",
            audience="https://api.eathub.example",
            client_id="mcp-client",
        )
        with self.assertRaises(PermissionError):
            self.authenticate()
        self.assertEqual(self.principal_resolver.calls, [])

    def test_rejects_wrong_issuer_or_audience_from_validator(self):
        for token in (
            ValidatedAccessToken(
                issuer="https://attacker.example",
                subject="opaque-subject",
                audience="https://api.eathub.example",
                client_id="mcp-client",
                principal_kind=TokenPrincipalKind.RESTAURANT_MEMBER,
                scopes=frozenset({"menu:read"}),
                issued_at=self.validated.issued_at,
                expires_at=self.validated.expires_at,
            ),
            ValidatedAccessToken(
                issuer="https://identity.example.test",
                subject="opaque-subject",
                audience="https://other-api.example",
                client_id="mcp-client",
                principal_kind=TokenPrincipalKind.RESTAURANT_MEMBER,
                scopes=frozenset({"menu:read"}),
                issued_at=self.validated.issued_at,
                expires_at=self.validated.expires_at,
            ),
        ):
            self.validator.token = token
            with self.subTest(issuer=token.issuer, audience=token.audience):
                with self.assertRaises(PermissionError):
                    self.authenticate()
        self.assertEqual(self.principal_resolver.calls, [])

    def test_rejects_unapproved_client_before_identity_lookup(self):
        self.validator.token = ValidatedAccessToken(
            issuer=self.validated.issuer,
            subject=self.validated.subject,
            audience=self.validated.audience,
            client_id="unapproved-client",
            principal_kind=TokenPrincipalKind.RESTAURANT_MEMBER,
            scopes=self.validated.scopes,
            issued_at=self.validated.issued_at,
            expires_at=self.validated.expires_at,
        )
        with self.assertRaises(PermissionError):
            self.authenticate()
        self.assertEqual(self.principal_resolver.calls, [])

    def test_provider_validation_failure_stops_before_identity_lookup(self):
        self.validator.error = AccessTokenValidationError()
        with self.assertRaises(AccessTokenValidationError):
            self.authenticate()
        self.assertEqual(self.principal_resolver.calls, [])

    def test_guest_token_uses_table_session_resolver_not_external_identity(self):
        guest = ValidatedAccessToken(
            issuer=self.validated.issuer,
            subject="session-scoped-subject",
            audience=self.validated.audience,
            client_id=self.validated.client_id,
            principal_kind=TokenPrincipalKind.ANONYMOUS_CUSTOMER,
            scopes=frozenset({"menu:read"}),
            issued_at=self.now,
            expires_at=self.now + timedelta(minutes=5),
            table_session_id="42",
        )
        guest_resolver = FakeGuestContextResolver()
        authenticator = OAuthMcpContextAuthenticator(
            token_validator=FakeTokenValidator(token=guest),
            principal_resolver=self.principal_resolver,
            guest_context_resolver=guest_resolver,
            expected_issuer="https://identity.example.test",
            expected_audience="https://api.eathub.example",
            allowed_client_ids=frozenset({"mcp-client"}),
        )
        result = authenticator.authenticate(
            bearer_token="opaque-bearer-token",
            business_selector="untrusted-business-selector",
            request_id="request-guest",
            correlation_id="correlation-guest",
            disclosure_purpose="restaurant_service",
        )
        self.assertEqual(len(guest_resolver.calls), 1)
        self.assertEqual(guest_resolver.calls[0]["token"].table_session_id, "42")
        self.assertEqual(guest_resolver.calls[0]["request_id"], "request-guest")
        self.assertEqual(self.principal_resolver.calls, [])
        self.assertEqual(result.context.execution.actor_type, "anonymous_customer")

    def test_guest_token_fails_closed_without_guest_resolver(self):
        self.validator.token = ValidatedAccessToken(
            issuer=self.validated.issuer,
            subject="session-scoped-subject",
            audience=self.validated.audience,
            client_id=self.validated.client_id,
            principal_kind=TokenPrincipalKind.ANONYMOUS_CUSTOMER,
            scopes=self.validated.scopes,
            issued_at=self.now,
            expires_at=self.now + timedelta(minutes=5),
            table_session_id="42",
        )
        with self.assertRaises(PermissionError):
            self.authenticate()
        self.assertEqual(self.principal_resolver.calls, [])


if __name__ == "__main__":
    unittest.main()
