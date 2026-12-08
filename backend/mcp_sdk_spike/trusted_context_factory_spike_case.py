"""Tests for trusted MCP HTTP metadata extraction and context construction."""
import unittest
from types import SimpleNamespace

from mcp_sdk_spike.trusted_context_factory import McpOAuthTrustedContextFactory


class Headers(dict):
    def __init__(self, values=None):
        super().__init__((key.lower(), value) for key, value in (values or {}).items())

    def get(self, key, default=None):
        return super().get(key.lower(), default)


class FakeAuthenticator:
    def __init__(self):
        self.calls = []

    def authenticate(self, **kwargs):
        self.calls.append(kwargs)
        return SimpleNamespace(execution=SimpleNamespace(channel="mcp"))


class McpOAuthTrustedContextFactoryTests(unittest.TestCase):
    def setUp(self):
        self.authenticator = FakeAuthenticator()
        self.factory = McpOAuthTrustedContextFactory(
            authenticator=self.authenticator,
            disclosure_purpose="restaurant_service",
        )

    def context(self, headers=None, **overrides):
        request = SimpleNamespace(headers=Headers(headers or {}))
        values = {
            "request": request,
            "request_id": "client-controlled-protocol-id",
            "meta": {"business_id": "attacker-business"},
            "session": SimpleNamespace(session_id="client-transport-session"),
        }
        values.update(overrides)
        return SimpleNamespace(**values)

    def test_extracts_bearer_and_only_uses_business_header_as_selector(self):
        result = self.factory.resolve(self.context({
            "Authorization": "Bearer signed-access-token",
            "X-Business-Id": "business-7",
            "X-Request-Id": "attacker-request-id",
        }))
        self.assertEqual(result.execution.channel, "mcp")
        call = self.authenticator.calls[0]
        self.assertEqual(call["bearer_token"], "signed-access-token")
        self.assertEqual(call["business_selector"], "business-7")
        self.assertEqual(call["disclosure_purpose"], "restaurant_service")
        self.assertNotEqual(call["request_id"], "client-controlled-protocol-id")
        self.assertNotEqual(call["request_id"], "attacker-request-id")
        self.assertNotEqual(call["correlation_id"], "attacker-request-id")

    def test_rejects_missing_or_malformed_authorization(self):
        for authorization in (None, "", "Basic abc", "Bearer", "Bearer a b"):
            headers = {} if authorization is None else {"Authorization": authorization}
            with self.subTest(authorization=authorization):
                with self.assertRaises(PermissionError):
                    self.factory.resolve(self.context(headers))
        self.assertEqual(self.authenticator.calls, [])

    def test_rejects_missing_http_request_and_invalid_selector(self):
        with self.assertRaises(PermissionError):
            self.factory.resolve(SimpleNamespace(request=None))
        with self.assertRaises(PermissionError):
            self.factory.resolve(self.context({
                "Authorization": "Bearer signed-access-token",
                "X-Business-Id": "x" * 129,
            }))
        self.assertEqual(self.authenticator.calls, [])

    def test_does_not_read_mcp_meta_or_transport_session_as_authority(self):
        self.factory.resolve(self.context({
            "Authorization": "Bearer signed-access-token",
        }))
        call = self.authenticator.calls[0]
        self.assertIsNone(call["business_selector"])
        self.assertEqual(set(call), {
            "bearer_token",
            "business_selector",
            "request_id",
            "correlation_id",
            "disclosure_purpose",
        })


if __name__ == "__main__":
    unittest.main()
