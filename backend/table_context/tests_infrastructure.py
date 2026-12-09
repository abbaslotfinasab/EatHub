from datetime import timedelta

from django.test import TestCase
from django.utils import timezone

from accounts.models import Business
from table_context.infrastructure.repositories import (
    DjangoHandoffRepository,
    DjangoQrCredentialRepository,
    DjangoTableRepository,
    DjangoTableSessionRepository,
    DjangoUnitOfWork,
)
from table_context.models import Table


class DjangoTableContextRepositoryTests(TestCase):
    def setUp(self):
        self.business = Business.objects.create(name="Tenant One")
        self.other_business = Business.objects.create(name="Tenant Two")
        self.table = Table.objects.create(business=self.business, label="A-01")
        self.other_table = Table.objects.create(
            business=self.other_business, label="B-01"
        )
        self.tables = DjangoTableRepository()
        self.qrs = DjangoQrCredentialRepository()
        self.sessions = DjangoTableSessionRepository()
        self.handoffs = DjangoHandoffRepository()
        self.now = timezone.now()

    def test_table_repository_scopes_reads_locks_and_updates_to_tenant(self):
        self.assertIsNone(self.tables.get_for_tenant(
            business_id=self.other_business.pk, table_id=self.table.pk
        ))
        with DjangoUnitOfWork():
            self.assertIsNone(self.tables.lock_for_tenant(
                business_id=self.other_business.pk, table_id=self.table.pk
            ))
        self.tables.set_active(
            business_id=self.other_business.pk,
            table_id=self.table.pk,
            is_active=False,
        )
        self.table.refresh_from_db()
        self.assertTrue(self.table.is_active)

    def _create_credential(self):
        return self.qrs.create(
            business_id=self.business.pk,
            table_id=self.table.pk,
            token_digest="a" * 64,
            key_version="v1",
            issued_at=self.now,
            actor_id=None,
        )

    def test_qr_repository_enforces_tenant_scope(self):
        credential = self._create_credential()
        self.assertIsNotNone(credential)
        self.assertIsNone(self.qrs.get_active_by_digest(
            business_id=self.other_business.pk,
            token_digest="a" * 64,
        ))
        with DjangoUnitOfWork():
            self.assertIsNone(self.tables.lock_for_tenant(
                business_id=self.other_business.pk,
                table_id=self.table.pk,
            ))
        with DjangoUnitOfWork():
            self.assertIsNotNone(self.tables.lock_for_tenant(
                business_id=self.business.pk,
                table_id=self.table.pk,
            ))
            self.assertFalse(self.qrs.revoke(
                business_id=self.other_business.pk,
                credential_id=credential.credential_id,
                revoked_at=self.now,
            ))
        with DjangoUnitOfWork():
            self.assertIsNotNone(self.tables.lock_for_tenant(
                business_id=self.business.pk,
                table_id=self.table.pk,
            ))
            self.assertTrue(self.qrs.revoke(
                business_id=self.business.pk,
                credential_id=credential.credential_id,
                revoked_at=self.now,
            ))

    def test_session_and_handoff_repositories_are_tenant_scoped_and_one_time(self):
        credential = self._create_credential()
        self.assertIsNone(self.sessions.create(
            business_id=self.other_business.pk,
            credential_id=credential.credential_id,
            expires_at=self.now + timedelta(minutes=10),
        ))
        session = self.sessions.create(
            business_id=self.business.pk,
            credential_id=credential.credential_id,
            expires_at=self.now + timedelta(minutes=10),
        )
        self.assertIsNotNone(session)
        self.assertIsNone(self.handoffs.create(
            business_id=self.other_business.pk,
            session_id=session.session_id,
            code_digest="b" * 64,
            key_version="v1",
            created_at=self.now,
            expires_at=self.now + timedelta(minutes=5),
        ))
        handoff = self.handoffs.create(
            business_id=self.business.pk,
            session_id=session.session_id,
            code_digest="b" * 64,
            key_version="v1",
            created_at=self.now,
            expires_at=self.now + timedelta(minutes=5),
        )
        self.assertIsNotNone(handoff)

        located = self.handoffs.get_unconsumed_by_digest(
            code_digests=("b" * 64,), now=self.now
        )
        self.assertEqual(located.handoff_id, handoff.handoff_id)
        self.assertIsNone(self.sessions.get_for_tenant(
            business_id=self.other_business.pk,
            session_id=session.session_id,
        ))

        with DjangoUnitOfWork():
            self.assertIsNone(self.tables.lock_for_tenant(
                business_id=self.other_business.pk,
                table_id=self.table.pk,
            ))
            self.assertIsNone(self.handoffs.consume_locked(
                business_id=self.other_business.pk,
                session_id=session.session_id,
                handoff_id=handoff.handoff_id,
                code_digests=("b" * 64,),
                now=self.now,
            ))

        with DjangoUnitOfWork():
            self.assertIsNotNone(self.tables.lock_for_tenant(
                business_id=self.business.pk,
                table_id=self.table.pk,
            ))
            self.assertIsNotNone(self.qrs.lock_active_for_tenant(
                business_id=self.business.pk,
                table_id=self.table.pk,
                credential_id=credential.credential_id,
                token_digest=credential.token_digest,
            ))
            self.assertIsNotNone(self.sessions.lock_unissued_active_for_tenant(
                business_id=self.business.pk,
                table_id=self.table.pk,
                credential_id=credential.credential_id,
                session_id=session.session_id,
                now=self.now,
            ))
            consumed = self.handoffs.consume_locked(
                business_id=self.business.pk,
                session_id=session.session_id,
                handoff_id=handoff.handoff_id,
                code_digests=("b" * 64,),
                now=self.now,
            )
            self.assertIsNotNone(consumed)
            self.assertEqual(consumed.consumed_at, self.now)

        with DjangoUnitOfWork():
            self.assertIsNotNone(self.tables.lock_for_tenant(
                business_id=self.business.pk,
                table_id=self.table.pk,
            ))
            self.assertIsNotNone(self.qrs.lock_active_for_tenant(
                business_id=self.business.pk,
                table_id=self.table.pk,
                credential_id=credential.credential_id,
                token_digest=credential.token_digest,
            ))
            self.assertIsNotNone(self.sessions.lock_unissued_active_for_tenant(
                business_id=self.business.pk,
                table_id=self.table.pk,
                credential_id=credential.credential_id,
                session_id=session.session_id,
                now=self.now,
            ))
            self.assertIsNone(self.handoffs.consume_locked(
                business_id=self.business.pk,
                session_id=session.session_id,
                handoff_id=handoff.handoff_id,
                code_digests=("b" * 64,),
                now=self.now,
            ))

        self.assertFalse(self.sessions.revoke(
            business_id=self.other_business.pk,
            session_id=session.session_id,
            revoked_at=self.now,
        ))
        self.assertTrue(self.sessions.revoke(
            business_id=self.business.pk,
            session_id=session.session_id,
            revoked_at=self.now,
        ))

    def test_bootstrap_digest_lookup_resolves_tenant_only_for_active_resources(self):
        credential = self._create_credential()
        found = self.qrs.resolve_active_by_digest(token_digest="a" * 64)
        self.assertEqual(found.business_id, self.business.pk)
        self.assertEqual(found.credential_id, credential.credential_id)
        with DjangoUnitOfWork():
            self.assertIsNotNone(self.tables.lock_for_tenant(
                business_id=self.business.pk,
                table_id=self.table.pk,
            ))
            self.assertTrue(self.qrs.revoke(
                business_id=self.business.pk,
                credential_id=credential.credential_id,
                revoked_at=self.now,
            ))
        self.assertIsNone(self.qrs.resolve_active_by_digest(token_digest="a" * 64))
