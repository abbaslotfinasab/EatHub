from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeoutError
from datetime import timedelta
from threading import Event

from django.db import IntegrityError, connection, transaction
from django.core.exceptions import ValidationError
from django.test import TestCase, TransactionTestCase
from django.db import close_old_connections
from django.utils import timezone

from accounts.application.deactivate_business import DeactivateBusiness, BusinessNotFoundError
from accounts.infrastructure.django.business_lifecycle_repository import DjangoBusinessLifecycleRepository
from accounts.models import Business
from table_context.models import Table, TableQrCredential, TableSession
from table_context.infrastructure.repositories import DjangoTableRepository, DjangoUnitOfWork


class BusinessLifecycleTests(TestCase):
    def setUp(self):
        self.business = Business.objects.create(name="Lifecycle Test", slug="lifecycle-test")
        self.table = Table.objects.create(business=self.business, label="A1")
        self.qr = TableQrCredential.objects.create(
            table=self.table, token_digest="a" * 64, key_version="v1",
            issued_at=timezone.now(),
        )
        self.session = TableSession.objects.create(
            qr_credential=self.qr, expires_at=timezone.now() + timedelta(hours=1),
        )

    def test_deactivation_revokes_descendant_context_in_one_transaction(self):
        DeactivateBusiness(DjangoBusinessLifecycleRepository()).execute(
            business_id=self.business.pk
        )
        self.business.refresh_from_db()
        self.table.refresh_from_db()
        self.qr.refresh_from_db()
        self.session.refresh_from_db()
        self.assertFalse(self.business.is_active)
        self.assertFalse(self.table.is_active)
        self.assertIsNotNone(self.qr.revoked_at)
        self.assertIsNotNone(self.session.revoked_at)

    def test_deactivation_is_not_a_reactivation_or_repeat_operation(self):
        use_case = DeactivateBusiness(DjangoBusinessLifecycleRepository())
        use_case.execute(business_id=self.business.pk)
        with self.assertRaises(BusinessNotFoundError):
            use_case.execute(business_id=self.business.pk)
        self.business.refresh_from_db()
        self.assertFalse(self.business.is_active)

    def test_model_save_cannot_change_business_active_state(self):
        self.business.is_active = False
        with self.assertRaises(ValidationError):
            self.business.save(update_fields=("is_active", "updated_at"))

    def test_queryset_update_cannot_change_business_active_state(self):
        with self.assertRaises(ValidationError):
            Business.objects.filter(pk=self.business.pk).update(is_active=False)


class BusinessLifecyclePostgresConcurrencyTests(TransactionTestCase):
    reset_sequences = True

    def setUp(self):
        self.business = Business.objects.create(name="Lifecycle Race", slug="lifecycle-race")
        self.table = Table.objects.create(business=self.business, label="RACE-01")
        self.qr = TableQrCredential.objects.create(
            table=self.table, token_digest="c" * 64, key_version="v1",
            issued_at=timezone.now(),
        )
        self.session = TableSession.objects.create(
            qr_credential=self.qr, expires_at=timezone.now() + timedelta(hours=1),
        )

    def test_database_trigger_rejects_direct_active_state_update(self):
        if connection.vendor != "postgresql":
            self.skipTest("PostgreSQL trigger enforcement is required")

        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                with connection.cursor() as cursor:
                    cursor.execute(
                        "UPDATE accounts_business SET is_active = FALSE WHERE id = %s",
                        [self.business.pk],
                    )

    def test_database_trigger_rejects_business_reactivation(self):
        if connection.vendor != "postgresql":
            self.skipTest("PostgreSQL trigger enforcement is required")

        DeactivateBusiness(DjangoBusinessLifecycleRepository()).execute(
            business_id=self.business.pk
        )
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                with connection.cursor() as cursor:
                    cursor.execute(
                        "UPDATE accounts_business SET is_active = TRUE WHERE id = %s",
                        [self.business.pk],
                    )

    def test_deactivation_waits_for_inflight_table_context_root_lock(self):
        if connection.vendor != "postgresql":
            self.skipTest("PostgreSQL row-lock semantics are required")

        root_locked = Event()
        release_writer = Event()
        deactivation_started = Event()

        def table_context_writer():
            close_old_connections()
            try:
                with DjangoUnitOfWork():
                    locked = DjangoTableRepository().lock_for_tenant(
                        business_id=self.business.pk, table_id=self.table.pk
                    )
                    if locked is None:
                        raise AssertionError("active table should be lockable")
                    root_locked.set()
                    if not release_writer.wait(timeout=10):
                        raise TimeoutError("test did not release lifecycle writer")
            finally:
                close_old_connections()

        def deactivate():
            close_old_connections()
            try:
                deactivation_started.set()
                DeactivateBusiness(DjangoBusinessLifecycleRepository()).execute(
                    business_id=self.business.pk
                )
            finally:
                close_old_connections()

        with ThreadPoolExecutor(max_workers=2) as pool:
            writer = pool.submit(table_context_writer)
            self.assertTrue(root_locked.wait(timeout=5))
            deactivation = pool.submit(deactivate)
            self.assertTrue(deactivation_started.wait(timeout=5))
            try:
                with self.assertRaises(FutureTimeoutError):
                    deactivation.result(timeout=0.2)
            finally:
                release_writer.set()
            writer.result(timeout=5)
            deactivation.result(timeout=5)

        self.business.refresh_from_db()
        self.table.refresh_from_db()
        self.qr.refresh_from_db()
        self.session.refresh_from_db()
        self.assertFalse(self.business.is_active)
        self.assertFalse(self.table.is_active)
        self.assertIsNotNone(self.qr.revoked_at)
        self.assertIsNotNone(self.session.revoked_at)
