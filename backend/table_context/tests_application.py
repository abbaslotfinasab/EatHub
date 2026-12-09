from datetime import datetime, timezone as datetime_timezone
from django.test import TestCase

from accounts.models import Business
from table_context.application.use_cases import (
    DeactivateTable,
    IssueQrCredential,
    RevokeQrCredential,
    ResolveQrToken,
    TableUnavailable,
)
from table_context.infrastructure.repositories import (
    DjangoQrCredentialRepository,
    DjangoTableRepository,
    DjangoTableSessionRepository,
    DjangoUnitOfWork,
)
from table_context.models import Table, TableQrCredential, TableSession


class FixedClock:
    def now(self):
        return datetime(2026, 12, 8, 12, 0, tzinfo=datetime_timezone.utc)


class FixedMaterial:
    def __init__(self, token, digest):
        self.token = token
        self.digest = digest

    def issue_qr(self):
        return self.token, self.digest, "test-v1"


class FixedSecretMaterial:
    def __init__(self, qr_digest):
        self.qr_digest = qr_digest

    def candidates(self, purpose, raw_value):
        return (self.qr_digest,)

    def issue(self, purpose):
        return ("one-time-handoff", "h" * 64, "test-v1")


class TableContextApplicationUseCaseTests(TestCase):
    def setUp(self):
        self.business = Business.objects.create(name="Application Use Case Test")
        self.table = Table.objects.create(business=self.business, label="APP-01")
        self.other_business = Business.objects.create(name="Other Tenant")
        self.tables = DjangoTableRepository()
        self.qrs = DjangoQrCredentialRepository()
        self.sessions = DjangoTableSessionRepository()
        self.uow = DjangoUnitOfWork
        self.clock = FixedClock()

    def test_issue_qr_rotates_existing_credential_and_returns_raw_once(self):
        first = self.qrs.create(
            business_id=self.business.pk,
            table_id=self.table.pk,
            token_digest="a" * 64,
            key_version="v1",
            issued_at=self.clock.now(),
            actor_id=None,
        )
        use_case = IssueQrCredential(
            tables=self.tables,
            credentials=self.qrs,
            uow_factory=self.uow,
            clock=self.clock,
            material=FixedMaterial("new-raw-token", "b" * 64),
        )
        result = use_case.execute(
            business_id=self.business.pk, table_id=self.table.pk, actor_id=None
        )
        self.assertEqual(result.raw_token, "new-raw-token")
        self.assertIsNotNone(
            TableQrCredential.objects.get(pk=first.credential_id).revoked_at
        )
        self.assertEqual(
            TableQrCredential.objects.filter(
                table=self.table, revoked_at__isnull=True
            ).count(),
            1,
        )

    def test_issue_qr_cannot_cross_tenant_boundary(self):
        use_case = IssueQrCredential(
            tables=self.tables,
            credentials=self.qrs,
            uow_factory=self.uow,
            clock=self.clock,
            material=FixedMaterial("raw-token", "c" * 64),
        )
        with self.assertRaises(TableUnavailable):
            use_case.execute(
                business_id=self.other_business.pk,
                table_id=self.table.pk,
                actor_id=None,
            )
        self.assertFalse(
            TableQrCredential.objects.filter(table=self.table).exists()
        )

    def test_issue_qr_rejects_inactive_business(self):
        self.business.is_active = False
        self.business.save(update_fields=("is_active", "updated_at"))
        use_case = IssueQrCredential(
            tables=self.tables,
            credentials=self.qrs,
            uow_factory=self.uow,
            clock=self.clock,
            material=FixedMaterial("raw-token", "d" * 64),
        )
        with self.assertRaises(TableUnavailable):
            use_case.execute(
                business_id=self.business.pk, table_id=self.table.pk, actor_id=None
            )

    def test_revoke_qr_is_tenant_scoped(self):
        credential = self.qrs.create(
            business_id=self.business.pk,
            table_id=self.table.pk,
            token_digest="e" * 64,
            key_version="v1",
            issued_at=self.clock.now(),
            actor_id=None,
        )
        use_case = RevokeQrCredential(
            tables=self.tables,
            credentials=self.qrs,
            uow_factory=self.uow,
            clock=self.clock,
        )
        with self.assertRaises(TableUnavailable):
            use_case.execute(
                business_id=self.other_business.pk,
                credential_id=credential.credential_id,
            )
        self.assertIsNone(
            TableQrCredential.objects.get(pk=credential.credential_id).revoked_at
        )


    def test_revoke_qr_fails_closed_when_business_is_inactive(self):
        credential = self.qrs.create(
            business_id=self.business.pk,
            table_id=self.table.pk,
            token_digest="9" * 64,
            key_version="v1",
            issued_at=self.clock.now(),
            actor_id=None,
        )
        self.business.is_active = False
        self.business.save(update_fields=("is_active", "updated_at"))
        use_case = RevokeQrCredential(
            tables=self.tables,
            credentials=self.qrs,
            uow_factory=self.uow,
            clock=self.clock,
        )
        with self.assertRaises(TableUnavailable):
            use_case.execute(
                business_id=self.business.pk,
                credential_id=credential.credential_id,
            )
        self.assertIsNone(
            TableQrCredential.objects.get(pk=credential.credential_id).revoked_at
        )

    def test_qr_bootstrap_locks_parent_chain_before_creating_session_and_handoff(self):
        credential = self.qrs.create(
            business_id=self.business.pk,
            table_id=self.table.pk,
            token_digest="7" * 64,
            key_version="v1",
            issued_at=self.clock.now(),
            actor_id=None,
        )
        use_case = ResolveQrToken(
            tables=self.tables,
            credentials=self.qrs,
            sessions=self.sessions,
            handoffs=__import__(
                "table_context.infrastructure.repositories",
                fromlist=["DjangoHandoffRepository"],
            ).DjangoHandoffRepository(),
            uow_factory=self.uow,
            clock=self.clock,
            material=FixedSecretMaterial("7" * 64),
            session_ttl=__import__("datetime").timedelta(minutes=30),
            handoff_ttl=__import__("datetime").timedelta(minutes=5),
        )
        result = use_case.execute(raw_token="opaque-qr-token")
        self.assertEqual(result.business_id, self.business.pk)
        self.assertEqual(result.table_id, self.table.pk)
        session = TableSession.objects.get(pk=result.table_session_id)
        self.assertEqual(session.qr_credential_id, credential.credential_id)
        self.assertTrue(
            __import__("table_context.models", fromlist=["TableHandoffCode"])
            .TableHandoffCode.objects.filter(
                table_session=session, code_digest="h" * 64
            ).exists()
        )

    def test_qr_bootstrap_fails_if_credential_is_revoked_before_locked_revalidation(self):
        credential = self.qrs.create(
            business_id=self.business.pk,
            table_id=self.table.pk,
            token_digest="8" * 64,
            key_version="v1",
            issued_at=self.clock.now(),
            actor_id=None,
        )
        self.qrs.revoke(
            business_id=self.business.pk,
            credential_id=credential.credential_id,
            revoked_at=self.clock.now(),
        )
        use_case = ResolveQrToken(
            tables=self.tables,
            credentials=self.qrs,
            sessions=self.sessions,
            handoffs=__import__(
                "table_context.infrastructure.repositories",
                fromlist=["DjangoHandoffRepository"],
            ).DjangoHandoffRepository(),
            uow_factory=self.uow,
            clock=self.clock,
            material=FixedSecretMaterial("8" * 64),
            session_ttl=__import__("datetime").timedelta(minutes=30),
            handoff_ttl=__import__("datetime").timedelta(minutes=5),
        )
        with self.assertRaises(TableUnavailable):
            use_case.execute(raw_token="opaque-qr-token")
        self.assertFalse(TableSession.objects.filter(qr_credential=credential.credential_id).exists())

    def test_deactivate_table_revokes_qrs_and_sessions_within_tenant(self):
        credential = self.qrs.create(
            business_id=self.business.pk,
            table_id=self.table.pk,
            token_digest="f" * 64,
            key_version="v1",
            issued_at=self.clock.now(),
            actor_id=None,
        )
        session = self.sessions.create(
            business_id=self.business.pk,
            credential_id=credential.credential_id,
            expires_at=datetime(2026, 12, 9, 12, 0, tzinfo=datetime_timezone.utc),
        )
        use_case = DeactivateTable(
            tables=self.tables,
            credentials=self.qrs,
            sessions=self.sessions,
            uow_factory=self.uow,
            clock=self.clock,
        )
        use_case.execute(business_id=self.business.pk, table_id=self.table.pk)
        self.table.refresh_from_db()
        self.assertFalse(self.table.is_active)
        self.assertIsNotNone(
            TableQrCredential.objects.get(pk=credential.credential_id).revoked_at
        )
        self.assertIsNotNone(
            TableSession.objects.get(pk=session.session_id).revoked_at
        )
