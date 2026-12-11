"""End-to-end PostgreSQL races between QR bootstrap and tenant deactivation."""

from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeoutError
from threading import Event
from unittest import skipUnless

from django.db import close_old_connections, connection
from django.test import TransactionTestCase, override_settings

from accounts.models import Business
from accounts.composition import deactivate_business
from table_context.application.use_cases import TableUnavailable
from table_context.infrastructure.runtime import build_resolve_qr_token
from table_context.models import Table, TableHandoffCode, TableQrCredential, TableSession
from table_context.services import issue_qr_credential


@skipUnless(connection.vendor == "postgresql", "PostgreSQL row-lock semantics are required.")
@override_settings(
    TABLE_CONTEXT_HMAC_KEYS={"v1": "k" * 32},
    TABLE_CONTEXT_ACTIVE_HMAC_KEY_VERSION="v1",
)
class QrBootstrapBusinessDeactivationRaceTests(TransactionTestCase):
    reset_sequences = True

    def setUp(self):
        self.business = Business.objects.create(name="QR Business Lifecycle Race")
        self.table = Table.objects.create(business=self.business, label="QR-RACE-01")
        self.issued = issue_qr_credential(
            business_id=self.business.pk,
            table_id=self.table.pk,
        )

    def test_deactivation_wins_after_qr_locator_and_bootstrap_creates_nothing(self):
        locator_read = Event()
        deactivation_committed = Event()
        resolver = build_resolve_qr_token()
        delegate = resolver.credentials

        class PausingQrRepository:
            def resolve_active_by_digest(self, *, token_digest):
                locator = delegate.resolve_active_by_digest(token_digest=token_digest)
                locator_read.set()
                if not deactivation_committed.wait(timeout=10):
                    raise TimeoutError("Business deactivation did not complete.")
                return locator

            def __getattr__(self, name):
                return getattr(delegate, name)

        resolver.credentials = PausingQrRepository()

        def scan():
            close_old_connections()
            try:
                try:
                    return resolver.execute(raw_token=self.issued.raw_token)
                except TableUnavailable:
                    return None
            finally:
                close_old_connections()

        def deactivate():
            close_old_connections()
            try:
                deactivate_business().execute(business_id=self.business.pk)
            finally:
                close_old_connections()

        with ThreadPoolExecutor(max_workers=2) as pool:
            scan_future = pool.submit(scan)
            self.assertTrue(locator_read.wait(timeout=5))
            deactivation_future = pool.submit(deactivate)
            deactivation_future.result(timeout=10)
            deactivation_committed.set()
            self.assertIsNone(scan_future.result(timeout=10))

        self.assertFalse(
            TableSession.objects.filter(qr_credential__table=self.table).exists()
        )
        self.assertFalse(
            TableHandoffCode.objects.filter(
                table_session__qr_credential__table=self.table
            ).exists()
        )
        self.business.refresh_from_db()
        self.table.refresh_from_db()
        self.assertFalse(self.business.is_active)
        self.assertFalse(self.table.is_active)

    def test_bootstrap_wins_then_deactivation_revokes_its_new_session(self):
        bootstrap_inside_transaction = Event()
        release_bootstrap = Event()
        deactivation_started = Event()
        resolver = build_resolve_qr_token()
        delegate = resolver.handoffs

        class PausingHandoffRepository:
            def create(self, **kwargs):
                handoff = delegate.create(**kwargs)
                bootstrap_inside_transaction.set()
                if not release_bootstrap.wait(timeout=10):
                    raise TimeoutError("Test did not release QR bootstrap.")
                return handoff

            def __getattr__(self, name):
                return getattr(delegate, name)

        resolver.handoffs = PausingHandoffRepository()

        def scan():
            close_old_connections()
            try:
                return resolver.execute(raw_token=self.issued.raw_token)
            finally:
                close_old_connections()

        def deactivate():
            close_old_connections()
            try:
                deactivation_started.set()
                deactivate_business().execute(business_id=self.business.pk)
            finally:
                close_old_connections()

        with ThreadPoolExecutor(max_workers=2) as pool:
            scan_future = pool.submit(scan)
            self.assertTrue(bootstrap_inside_transaction.wait(timeout=5))
            deactivation_future = pool.submit(deactivate)
            self.assertTrue(deactivation_started.wait(timeout=5))
            try:
                with self.assertRaises(FutureTimeoutError):
                    deactivation_future.result(timeout=0.2)
            finally:
                release_bootstrap.set()

            resolved = scan_future.result(timeout=10)
            deactivation_future.result(timeout=10)

        session = TableSession.objects.get(pk=resolved.table_session_id)
        handoff = TableHandoffCode.objects.get(table_session=session)
        credential = TableQrCredential.objects.get(pk=self.issued.credential_id)
        self.business.refresh_from_db()
        self.table.refresh_from_db()
        self.assertFalse(self.business.is_active)
        self.assertFalse(self.table.is_active)
        self.assertIsNotNone(credential.revoked_at)
        self.assertIsNotNone(session.revoked_at)
        self.assertIsNotNone(handoff.expires_at)
