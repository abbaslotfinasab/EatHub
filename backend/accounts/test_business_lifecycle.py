from datetime import timedelta

from django.test import TestCase
from django.utils import timezone

from accounts.application.deactivate_business import DeactivateBusiness, BusinessNotFoundError
from accounts.infrastructure.django.business_lifecycle_repository import DjangoBusinessLifecycleRepository
from accounts.models import Business
from table_context.models import Table, TableQrCredential, TableSession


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
