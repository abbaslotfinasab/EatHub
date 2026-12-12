from hashlib import sha256
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock

from django.test import override_settings

from mcp_runtime.dot_activity import DotAccessTokenActivityChecker


class DotAccessTokenActivityCheckerTests(TestCase):
    def setUp(self):
        self._client_settings = override_settings(MCP_OAUTH_CLIENT_ENABLED={"client-123": True})
        self._client_settings.enable()
        self.addCleanup(self._client_settings.disable)
        self.bearer = "signed.jwt.access-token"
        self.checksum = sha256(self.bearer.encode("utf-8")).hexdigest()
        self.record = SimpleNamespace(
            application=SimpleNamespace(client_id="client-123"),
            resource=["https://mcp.example.test"],
            scope="eathub:mcp:read",
            is_expired=Mock(return_value=False),
        )
        self.queryset = Mock()
        self.queryset.first.return_value = self.record
        self.manager = Mock()
        self.manager.select_related.return_value = self.manager
        self.manager.filter.return_value = self.queryset
        self.model = SimpleNamespace(objects=self.manager)
        self.checker = DotAccessTokenActivityChecker(
            access_token_model_provider=lambda: self.model,
        )

    def _check(self, **overrides):
        args = {
            "bearer_token": self.bearer,
            "expected_client_id": "client-123",
            "expected_audience": "https://mcp.example.test",
            "expected_scopes": frozenset({"eathub:mcp:read"}),
        }
        args.update(overrides)
        return self.checker.is_active(**args)

    def test_active_dot_row_is_accepted_using_checksum_lookup(self):
        self.assertTrue(self._check())
        self.manager.filter.assert_called_once_with(token_checksum=self.checksum)
        self.record.is_expired.assert_called_once_with()

    def test_missing_or_expired_token_is_inactive(self):
        self.queryset.first.return_value = None
        self.assertFalse(self._check())

        self.queryset.first.return_value = self.record
        self.record.is_expired.return_value = True
        self.assertFalse(self._check())

    def test_client_audience_and_scopes_must_match_exactly(self):
        self.assertFalse(self._check(expected_client_id="other-client"))
        self.assertFalse(self._check(expected_audience="https://other.example"))
        self.assertFalse(self._check(expected_scopes=frozenset({"eathub:mcp:read", "extra"})))

    def test_malformed_inputs_fail_closed_without_database_lookup(self):
        self.assertFalse(self._check(bearer_token=""))
        self.assertFalse(self._check(expected_scopes={"eathub:mcp:read"}))
        self.manager.filter.assert_not_called()
