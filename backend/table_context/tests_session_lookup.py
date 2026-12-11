from datetime import timedelta

from django.test import TestCase
from django.utils import timezone

from accounts.models import Business
from accounts.composition import deactivate_business
from table_context.infrastructure.session_lookup import DjangoActiveTableSessionReader
from table_context.models import Table, TableQrCredential, TableSession
from table_context.services import TableContextInvalid, resolve_table_session_id


class ActiveTableSessionLookupTests(TestCase):
    def setUp(self):
        self.now = timezone.now()
        self.session_counter = 0
        self.business = Business.objects.create(name="Guest Session Lookup")
        self.table = Table.objects.create(business=self.business, label="GUEST-01")
        self.credential = TableQrCredential.objects.create(
            table=self.table,
            token_digest="a" * 64,
            key_version="test-v1",
            issued_at=self.now - timedelta(minutes=10),
        )
        self.reader = DjangoActiveTableSessionReader()

    def create_session(self, **overrides):
        self.session_counter += 1
        values = {
            "qr_credential": self.credential,
            "session_token_digest": f"{self.session_counter:064x}",
            "session_key_version": "test-v1",
            "token_issued_at": self.now - timedelta(minutes=5),
            "expires_at": self.now + timedelta(minutes=30),
        }
        values.update(overrides)
        return TableSession.objects.create(**values)

    def test_resolves_active_issued_session_and_derives_tenant_from_database(self):
        session = self.create_session()
        result = self.reader.resolve_active_by_id(session_id=session.pk, now=self.now)
        self.assertEqual(result.business_id, self.business.pk)
        self.assertEqual(result.table_id, self.table.pk)
        self.assertEqual(result.table_session_id, session.pk)
        self.assertEqual(result.expires_at, session.expires_at)

    def test_unissued_session_is_not_authorized_by_signed_reference(self):
        session = self.create_session(
            session_token_digest=None,
            session_key_version=None,
            token_issued_at=None,
        )
        self.assertIsNone(
            self.reader.resolve_active_by_id(session_id=session.pk, now=self.now)
        )

    def test_expired_or_revoked_session_is_rejected(self):
        expired = self.create_session(expires_at=self.now - timedelta(seconds=1))
        revoked = self.create_session(
            session_token_digest="c" * 64,
            revoked_at=self.now - timedelta(seconds=1),
        )
        self.assertIsNone(
            self.reader.resolve_active_by_id(session_id=expired.pk, now=self.now)
        )
        self.assertIsNone(
            self.reader.resolve_active_by_id(session_id=revoked.pk, now=self.now)
        )

    def test_revoked_qr_inactive_table_and_inactive_business_are_rejected(self):
        revoked_qr_session = self.create_session()
        self.credential.revoked_at = self.now
        self.credential.save(update_fields=("revoked_at", "updated_at"))
        self.assertIsNone(
            self.reader.resolve_active_by_id(
                session_id=revoked_qr_session.pk, now=self.now
            )
        )

        self.credential.revoked_at = None
        self.credential.save(update_fields=("revoked_at", "updated_at"))
        inactive_table_session = self.create_session(
            session_token_digest="d" * 64,
        )
        self.table.is_active = False
        self.table.save(update_fields=("is_active", "updated_at"))
        self.assertIsNone(
            self.reader.resolve_active_by_id(
                session_id=inactive_table_session.pk, now=self.now
            )
        )

        self.table.is_active = True
        self.table.save(update_fields=("is_active", "updated_at"))
        inactive_business_session = self.create_session(
            session_token_digest="e" * 64,
        )
        deactivate_business().execute(business_id=self.business.pk)
        self.assertIsNone(
            self.reader.resolve_active_by_id(
                session_id=inactive_business_session.pk, now=self.now
            )
        )

    def test_public_service_returns_only_database_derived_session_context(self):
        session = self.create_session()
        result = resolve_table_session_id(str(session.pk))
        self.assertEqual(
            result,
            {
                "business_id": self.business.pk,
                "table_id": self.table.pk,
                "table_session_id": session.pk,
                "expires_at": session.expires_at,
            },
        )

    def test_public_service_rejects_noncanonical_or_unknown_session_reference(self):
        for invalid in ("0", "01", "-1", "1.0", "x", True, 0, -1):
            with self.subTest(value=invalid):
                with self.assertRaises(TableContextInvalid):
                    resolve_table_session_id(invalid)
        with self.assertRaises(TableContextInvalid):
            resolve_table_session_id("999999999")
