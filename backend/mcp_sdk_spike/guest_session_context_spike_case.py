"""Security tests for guest MCP TableSession context construction."""
import unittest
from datetime import datetime, timedelta, timezone

from capabilities.types import ActorType
from mcp_sdk_spike.guest_session_context import GuestTableSessionContextResolver
from mcp_sdk_spike.token_validation_contract import (
    TokenPrincipalKind,
    ValidatedAccessToken,
)


class SessionLookup:
    def __init__(self, result=None):
        self.result = result
        self.calls = []

    def resolve(self, *, table_session_id):
        self.calls.append(table_session_id)
        return self.result


class GuestTableSessionContextResolverTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime.now(timezone.utc)
        self.token = ValidatedAccessToken(
            issuer="https://identity.example.test",
            subject="guest-session-subject",
            audience="https://api.eathub.example",
            client_id="mcp-client",
            principal_kind=TokenPrincipalKind.ANONYMOUS_CUSTOMER,
            scopes=frozenset({"menu:read"}),
            issued_at=self.now,
            expires_at=self.now + timedelta(minutes=5),
            table_session_id="42",
        )
        self.lookup = SessionLookup(self.session_record())
        self.resolver = GuestTableSessionContextResolver(session_lookup=self.lookup)

    def session_record(self, **overrides):
        values = {
            "business_id": 7,
            "table_id": 19,
            "table_session_id": 42,
            "expires_at": self.now + timedelta(minutes=30),
        }
        values.update(overrides)
        return values

    def resolve(self, **overrides):
        values = {
            "token": self.token,
            "request_id": "request-1",
            "correlation_id": "correlation-1",
            "disclosure_purpose": "restaurant_service",
        }
        values.update(overrides)
        return self.resolver.resolve(**values)

    def test_builds_anonymous_session_scoped_execution_context(self):
        result = self.resolve()
        execution = result.execution
        self.assertEqual(self.lookup.calls, ["42"])
        self.assertEqual(execution.actor.actor_type, ActorType.ANONYMOUS_CUSTOMER)
        self.assertEqual(execution.actor.actor_id, "table-session:42")
        self.assertEqual(execution.actor.permissions, frozenset())
        self.assertEqual(execution.tenant.business_id, "7")
        self.assertEqual(execution.tenant.table_session_id, "42")
        self.assertEqual(execution.channel, "mcp")
        self.assertEqual(execution.request_id, "request-1")
        self.assertEqual(execution.correlation_id, "correlation-1")
        self.assertEqual(result.client_id, "mcp-client")
        self.assertEqual(result.oauth_scopes, frozenset({"menu:read"}))

    def test_rejects_member_token_without_looking_up_session(self):
        from dataclasses import replace

        member_token = replace(
            self.token,
            principal_kind=TokenPrincipalKind.RESTAURANT_MEMBER,
            table_session_id=None,
        )
        with self.assertRaises(PermissionError):
            self.resolve(token=member_token)
        self.assertEqual(self.lookup.calls, [])

    def test_rejects_missing_or_mismatched_session_record(self):
        self.lookup.result = None
        with self.assertRaises(PermissionError):
            self.resolve()

        self.lookup.result = self.session_record(table_session_id=43)
        with self.assertRaises(PermissionError):
            self.resolve()

    def test_rejects_invalid_tenant_or_session_identifiers(self):
        invalid_records = (
            self.session_record(business_id=0),
            self.session_record(business_id=True),
            self.session_record(table_id=0),
            self.session_record(table_id=True),
            self.session_record(table_session_id=0),
            self.session_record(table_session_id=True),
        )
        for result in invalid_records:
            self.lookup.result = result
            with self.subTest(result=result):
                with self.assertRaises(PermissionError):
                    self.resolve()

    def test_rejects_expired_session_even_when_lookup_returns_it(self):
        self.lookup.result = self.session_record(
            expires_at=self.now - timedelta(seconds=1)
        )
        with self.assertRaises(PermissionError):
            self.resolve()

    def test_rejects_missing_or_naive_session_expiry(self):
        self.lookup.result = self.session_record(expires_at=None)
        with self.assertRaises(PermissionError):
            self.resolve()
        self.lookup.result = self.session_record(
            expires_at=datetime(2026, 12, 9, 1, 0)
        )
        with self.assertRaises(PermissionError):
            self.resolve()

    def test_rejects_missing_server_request_metadata_before_lookup(self):
        for field in ("request_id", "correlation_id", "disclosure_purpose"):
            with self.subTest(field=field):
                with self.assertRaises(PermissionError):
                    self.resolve(**{field: ""})
        self.assertEqual(self.lookup.calls, [])


if __name__ == "__main__":
    unittest.main()
