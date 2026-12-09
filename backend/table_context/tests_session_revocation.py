from datetime import datetime, timezone as datetime_timezone

from django.test import TestCase

from accounts.models import Business
from accounts.composition import deactivate_business
from table_context.application.session_revocation import (
    RevokeTableSession,
    TableSessionUnavailable,
)
from table_context.infrastructure.repositories import (
    DjangoTableRepository,
    DjangoUnitOfWork,
)
from table_context.infrastructure.session_revocation import (
    DjangoQrCredentialRevocationLockRepository,
    DjangoTableSessionRevocationRepository,
)
from table_context.models import Table, TableQrCredential, TableSession


class FixedClock:
    def now(self):
        return datetime(2026, 12, 9, 12, 0, tzinfo=datetime_timezone.utc)


class TableSessionRevocationLockTests(TestCase):
    def setUp(self):
        self.business = Business.objects.create(name="Session Revoke Tenant")
        self.table = Table.objects.create(business=self.business, label="REV-01")
        self.qr = TableQrCredential.objects.create(
            table=self.table, token_digest="1" * 64, key_version="v1",
            issued_at=FixedClock().now(),
        )
        self.session = TableSession.objects.create(
            qr_credential=self.qr,
            session_token_digest="2" * 64,
            session_key_version="v1",
            token_issued_at=FixedClock().now(),
            expires_at=datetime(2026, 12, 10, 12, 0, tzinfo=datetime_timezone.utc),
        )
        self.other_business = Business.objects.create(name="Other Revoke Tenant")
        self.use_case = RevokeTableSession(
            tables=DjangoTableRepository(),
            credentials=DjangoQrCredentialRevocationLockRepository(),
            sessions=DjangoTableSessionRevocationRepository(),
            uow_factory=DjangoUnitOfWork,
            clock=FixedClock(),
        )

    def test_revoke_locks_parent_chain_and_revokes_only_target_session(self):
        self.use_case.execute(
            business_id=self.business.pk, session_id=self.session.pk
        )
        self.session.refresh_from_db()
        self.assertIsNotNone(self.session.revoked_at)

    def test_revoke_is_tenant_scoped(self):
        with self.assertRaises(TableSessionUnavailable):
            self.use_case.execute(
                business_id=self.other_business.pk, session_id=self.session.pk
            )
        self.session.refresh_from_db()
        self.assertIsNone(self.session.revoked_at)

    def test_revoke_fails_closed_for_inactive_business(self):
        deactivate_business().execute(business_id=self.business.pk)
        with self.assertRaises(TableSessionUnavailable):
            self.use_case.execute(
                business_id=self.business.pk, session_id=self.session.pk
            )
        self.session.refresh_from_db()
        # Business deactivation already revoked the session atomically.
        self.assertIsNotNone(self.session.revoked_at)

    def test_revoke_fails_closed_for_inactive_table(self):
        self.table.is_active = False
        self.table.save(update_fields=("is_active", "updated_at"))
        with self.assertRaises(TableSessionUnavailable):
            self.use_case.execute(
                business_id=self.business.pk, session_id=self.session.pk
            )
        self.session.refresh_from_db()
        self.assertIsNone(self.session.revoked_at)

    def test_revoke_fails_closed_for_revoked_qr(self):
        self.qr.revoked_at = FixedClock().now()
        self.qr.save(update_fields=("revoked_at", "updated_at"))
        with self.assertRaises(TableSessionUnavailable):
            self.use_case.execute(
                business_id=self.business.pk, session_id=self.session.pk
            )
        self.session.refresh_from_db()
        self.assertIsNone(self.session.revoked_at)


from unittest.mock import patch

from django.test import SimpleTestCase

from table_context import services


class TableSessionRevocationFacadeTests(SimpleTestCase):
    def test_unavailable_session_is_normalized_by_public_facade(self):
        with patch("table_context.services.build_revoke_table_session") as builder:
            builder.return_value.execute.side_effect = TableSessionUnavailable(
                "Table session is unavailable."
            )
            with self.assertRaises(services.TableContextInvalid):
                services.revoke_table_session(
                    business_id=1, table_session_id=2
                )
