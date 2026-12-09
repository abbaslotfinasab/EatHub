from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock

from django.test import SimpleTestCase

from table_context.application.use_cases import (
    ConsumeHandoffCode,
    ResolveQrToken,
    ResolveSessionCredential,
    TableUnavailable,
)


class FixedClock:
    def now(self):
        return datetime(2026, 12, 8, 12, 0, tzinfo=timezone.utc)


class FakeMaterial:
    def candidates(self, purpose, raw_value):
        return (f"{purpose}:{raw_value}:old", f"{purpose}:{raw_value}:new")

    def issue(self, purpose):
        return f"raw-{purpose}", f"digest-{purpose}", "key-v2"


class ApplicationExchangeUseCaseTests(SimpleTestCase):
    def setUp(self):
        self.clock = FixedClock()
        self.material = FakeMaterial()

    def test_qr_resolution_creates_fresh_session_and_handoff_atomically(self):
        tables = Mock()
        tables.lock_for_tenant.return_value = object()
        credentials = Mock()
        credentials.resolve_active_by_digest.return_value = SimpleNamespace(
            credential_id=8, business_id=3, table_id=5
        )
        credentials.lock_active_for_tenant.return_value = SimpleNamespace(
            credential_id=8, business_id=3, table_id=5
        )
        sessions = Mock()
        sessions.create.return_value = SimpleNamespace(
            session_id=13, expires_at=self.clock.now() + timedelta(minutes=60)
        )
        handoffs = Mock()
        handoffs.create.return_value = SimpleNamespace(
            expires_at=self.clock.now() + timedelta(minutes=5)
        )
        uow = MagicMock()
        use_case = ResolveQrToken(
            tables=tables, credentials=credentials, sessions=sessions, handoffs=handoffs,
            uow_factory=lambda: uow, clock=self.clock, material=self.material,
            session_ttl=timedelta(minutes=60), handoff_ttl=timedelta(minutes=5),
        )
        result = use_case.execute(raw_token="opaque-qr")
        self.assertEqual(result.business_id, 3)
        self.assertEqual(result.table_id, 5)
        self.assertEqual(result.table_session_id, 13)
        self.assertEqual(result.handoff_code, "raw-handoff")
        tables.lock_for_tenant.assert_called_once_with(business_id=3, table_id=5)
        credentials.lock_active_for_tenant.assert_called_once_with(
            business_id=3, table_id=5, credential_id=8,
            token_digest="qr:opaque-qr:old",
        )
        sessions.create.assert_called_once_with(
            business_id=3, credential_id=8,
            expires_at=self.clock.now() + timedelta(minutes=60),
        )
        handoffs.create.assert_called_once()
        uow.__enter__.assert_called_once()
        uow.__exit__.assert_called_once()

    def test_qr_resolution_rejects_unknown_digest(self):
        tables = Mock()
        credentials = Mock()
        credentials.resolve_active_by_digest.return_value = None
        sessions, handoffs = Mock(), Mock()
        use_case = ResolveQrToken(
            tables=tables, credentials=credentials, sessions=sessions, handoffs=handoffs,
            uow_factory=lambda: MagicMock(), clock=self.clock, material=self.material,
            session_ttl=timedelta(minutes=60), handoff_ttl=timedelta(minutes=5),
        )
        with self.assertRaises(TableUnavailable):
            use_case.execute(raw_token="unknown")
        sessions.create.assert_not_called()
        handoffs.create.assert_not_called()

    def test_handoff_exchange_consumes_then_attaches_session_digest_in_one_uow(self):
        tables = Mock()
        tables.lock_for_tenant.return_value = object()
        credentials = Mock()
        credentials.get_for_tenant.return_value = SimpleNamespace(
            credential_id=8, token_digest="qr-digest"
        )
        credentials.lock_active_for_tenant.return_value = SimpleNamespace(
            credential_id=8
        )
        handoffs = Mock()
        handoffs.get_unconsumed_by_digest.return_value = SimpleNamespace(
            business_id=3, session_id=13, handoff_id=21
        )
        handoffs.consume_locked.return_value = object()
        sessions = Mock()
        sessions.get_for_tenant.return_value = SimpleNamespace(
            table_id=5, credential_id=8
        )
        sessions.lock_unissued_active_for_tenant.return_value = SimpleNamespace(
            session_id=13
        )
        sessions.issue_token.return_value = SimpleNamespace(
            business_id=3, table_id=5, session_id=13,
            expires_at=self.clock.now() + timedelta(minutes=60),
        )
        uow = MagicMock()
        use_case = ConsumeHandoffCode(
            tables=tables, credentials=credentials, handoffs=handoffs,
            sessions=sessions, uow_factory=lambda: uow,
            clock=self.clock, material=self.material,
        )
        result = use_case.execute(raw_code="one-time-code")
        self.assertEqual(result.bearer_credential, "raw-session")
        self.assertEqual(result.business_id, 3)
        tables.lock_for_tenant.assert_called_once_with(business_id=3, table_id=5)
        credentials.get_for_tenant.assert_called_once_with(
            business_id=3, credential_id=8
        )
        credentials.lock_active_for_tenant.assert_called_once_with(
            business_id=3, table_id=5, credential_id=8, token_digest="qr-digest"
        )
        sessions.lock_unissued_active_for_tenant.assert_called_once_with(
            business_id=3, table_id=5, credential_id=8, session_id=13,
            now=self.clock.now(),
        )
        handoffs.consume_locked.assert_called_once_with(
            business_id=3, session_id=13, handoff_id=21,
            code_digests=("handoff:one-time-code:old", "handoff:one-time-code:new"),
            now=self.clock.now(),
        )
        sessions.issue_token.assert_called_once_with(
            business_id=3, session_id=13, token_digest="digest-session",
            key_version="key-v2", issued_at=self.clock.now(),
        )
        uow.__enter__.assert_called_once()
        uow.__exit__.assert_called_once()

    def test_handoff_exchange_fails_closed_when_session_cannot_be_issued(self):
        tables = Mock()
        tables.lock_for_tenant.return_value = object()
        credentials = Mock()
        credentials.get_for_tenant.return_value = SimpleNamespace(
            credential_id=8, token_digest="qr-digest"
        )
        credentials.lock_active_for_tenant.return_value = SimpleNamespace(
            credential_id=8
        )
        handoffs = Mock()
        handoffs.get_unconsumed_by_digest.return_value = SimpleNamespace(
            business_id=3, session_id=13, handoff_id=21
        )
        handoffs.consume_locked.return_value = object()
        sessions = Mock()
        sessions.get_for_tenant.return_value = SimpleNamespace(table_id=5, credential_id=8)
        sessions.lock_unissued_active_for_tenant.return_value = SimpleNamespace(session_id=13)
        sessions.issue_token.return_value = None
        use_case = ConsumeHandoffCode(
            tables=tables, credentials=credentials, handoffs=handoffs,
            sessions=sessions, uow_factory=lambda: MagicMock(),
            clock=self.clock, material=self.material,
        )
        with self.assertRaises(TableUnavailable):
            use_case.execute(raw_code="one-time-code")

    def test_session_resolution_uses_opaque_digest_bootstrap(self):
        sessions = Mock()
        expected = SimpleNamespace(
            business_id=3, table_id=5, session_id=13
        )
        sessions.get_active_by_digest.side_effect = [None, expected]
        use_case = ResolveSessionCredential(
            sessions=sessions, clock=self.clock, material=self.material
        )
        self.assertIs(use_case.execute(raw_credential="bearer"), expected)
        self.assertEqual(sessions.get_active_by_digest.call_count, 2)
