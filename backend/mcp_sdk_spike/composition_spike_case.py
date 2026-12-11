"""End-to-end in-process composition tests for the guest MCP trust boundary."""
import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from mcp_sdk_spike.composition import build_trusted_mcp_context_factory
from mcp_sdk_spike.token_validation_contract import (
    TokenPrincipalKind,
    ValidatedAccessToken,
)


class TokenValidator:
    def __init__(self, token):
        self.token = token
        self.calls = []

    def validate_access_token(self, **kwargs):
        self.calls.append(kwargs)
        return self.token


class MemberPrincipalResolver:
    def __init__(self):
        self.calls = []

    def resolve(self, **kwargs):
        self.calls.append(kwargs)
        raise AssertionError("Guest flow must not invoke ExternalIdentity resolution.")


class SessionLookup:
    def __init__(self, result):
        self.result = result
        self.calls = []

    def resolve(self, *, table_session_id):
        self.calls.append(table_session_id)
        return self.result


class Headers(dict):
    def __init__(self, values=None):
        super().__init__((key.lower(), value) for key, value in (values or {}).items())

    def get(self, key, default=None):
        return super().get(key.lower(), default)


class GuestMcpTrustBoundaryCompositionTests(unittest.TestCase):
    def test_guest_request_resolves_only_signed_session_and_live_database_context(self):
        now = datetime(2026, 12, 9, 0, 0, tzinfo=timezone.utc)
        token = ValidatedAccessToken(
            issuer="https://identity.example.test",
            subject="guest-session-subject",
            audience="https://api.eathub.example",
            client_id="mcp-client",
            principal_kind=TokenPrincipalKind.ANONYMOUS_CUSTOMER,
            scopes=frozenset({"menu:read"}),
            issued_at=now,
            expires_at=now + timedelta(minutes=5),
            table_session_id="42",
        )
        validator = TokenValidator(token)
        member_resolver = MemberPrincipalResolver()
        session_lookup = SessionLookup({
            "business_id": 7,
            "table_id": 19,
            "table_session_id": 42,
            "expires_at": now + timedelta(minutes=30),
        })
        factory = build_trusted_mcp_context_factory(
            token_validator=validator,
            principal_resolver=member_resolver,
            expected_issuer="https://identity.example.test",
            expected_audience="https://api.eathub.example",
            allowed_client_ids=frozenset({"mcp-client"}),
            disclosure_purpose="restaurant_service",
            session_lookup=session_lookup,
        )
        request_context = SimpleNamespace(
            request=SimpleNamespace(headers=Headers({
                "Authorization": "Bearer signed-access-token",
                "X-Business-Id": "attacker-selected-business",
            })),
            request_id="untrusted-protocol-request-id",
            meta={"table_session_id": "999"},
            session=SimpleNamespace(session_id="untrusted-transport-session"),
        )

        result = factory.resolve(request_context)
        execution = result.execution
        self.assertEqual(validator.calls, [{
            "bearer_token": "signed-access-token",
            "expected_issuer": "https://identity.example.test",
            "expected_audience": "https://api.eathub.example",
        }])
        self.assertEqual(session_lookup.calls, ["42"])
        self.assertEqual(member_resolver.calls, [])
        self.assertEqual(execution.actor.actor_type.value, "anonymous_customer")
        self.assertEqual(execution.actor.actor_id, "table-session:42")
        self.assertEqual(execution.actor.permissions, frozenset())
        self.assertEqual(execution.tenant.business_id, "7")
        self.assertEqual(execution.tenant.table_session_id, "42")
        self.assertNotEqual(execution.request_id, "untrusted-protocol-request-id")
        self.assertEqual(result.oauth_scopes, frozenset({"menu:read"}))


if __name__ == "__main__":
    unittest.main()
