from hashlib import sha256
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch
from datetime import timedelta

from django.utils import timezone

from django.test import override_settings

from mcp_runtime.dot_activity import DotAccessTokenActivityChecker


class DotAccessTokenActivityCheckerTests(TestCase):
    def setUp(self):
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
        self.signing_key = SimpleNamespace(status="active", verify_until=None)
        self.signing_queryset = Mock()
        self.signing_queryset.first.return_value = self.signing_key
        self.signing_manager = Mock()
        self.signing_manager.filter.return_value = self.signing_queryset
        self.signing_model = SimpleNamespace(
            objects=self.signing_manager,
            Status=SimpleNamespace(ACTIVE="active", VERIFY_ONLY="verify_only", REVOKED="revoked"),
        )
        self.client_registry_queryset = Mock()
        self.client_registry_queryset.first.return_value = SimpleNamespace(status="active")
        self.client_registry_manager = Mock()
        self.client_registry_manager.filter.return_value = self.client_registry_queryset
        self.client_registry_model = SimpleNamespace(
            objects=self.client_registry_manager,
            Status=SimpleNamespace(ACTIVE="active"),
        )
        self.checker = DotAccessTokenActivityChecker(
            access_token_model_provider=lambda: self.model,
            signing_key_model_provider=lambda: self.signing_model,
            client_model_provider=lambda: self.client_registry_model,
        )

    def _check(self, **overrides):
        args = {
            "bearer_token": self.bearer,
            "expected_client_id": "client-123",
            "expected_audience": "https://mcp.example.test",
            "expected_scopes": frozenset({"eathub:mcp:read"}),
            "expected_key_id": "managed-key-1",
        }
        args.update(overrides)
        return self.checker.is_active(**args)

    def test_active_dot_row_is_accepted_using_checksum_lookup(self):
        self.assertTrue(self._check())
        self.signing_manager.filter.assert_called_once_with(key_id="managed-key-1")
        self.manager.filter.assert_called_once_with(token_checksum=self.checksum)
        self.record.is_expired.assert_called_once_with()


    def test_legacy_settings_cannot_authorize_missing_registry_client(self):
        from django.test import override_settings
        self.client_registry_queryset.first.return_value = None
        with override_settings(MCP_OAUTH_CLIENT_ENABLED={"client-123": True}):
            self.assertFalse(self._check())
        self.manager.filter.assert_not_called()

    def test_verify_only_key_is_rejected_after_overlap_deadline(self):
        self.signing_key.status = "verify_only"
        self.signing_key.verify_until = timezone.now() - timedelta(seconds=1)
        self.assertFalse(self._check())
        self.manager.filter.assert_not_called()

    def test_verify_only_key_is_rejected_without_deadline(self):
        self.signing_key.status = "verify_only"
        self.signing_key.verify_until = None
        self.assertFalse(self._check())
        self.manager.filter.assert_not_called()

    def test_verify_only_key_is_accepted_before_deadline(self):
        self.signing_key.status = "verify_only"
        self.signing_key.verify_until = timezone.now() + timedelta(minutes=5)
        self.assertTrue(self._check())

    def test_emergency_revocation_rejects_previously_issued_token_even_if_signature_is_cached(self):
        # The cryptographic validator may still possess the old public key in
        # its JWKS cache. The online registry check is authoritative per request.
        self.signing_key.status = "revoked"
        self.assertFalse(self._check())
        self.manager.filter.assert_not_called()

    def test_unknown_or_retired_signing_key_fails_closed(self):
        self.signing_queryset.first.return_value = None
        self.assertFalse(self._check())
        self.signing_queryset.first.return_value = SimpleNamespace(status="retired")
        self.assertFalse(self._check())
        self.manager.filter.assert_not_called()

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
        self.assertFalse(self._check(expected_key_id=""))
        self.manager.filter.assert_not_called()
