from datetime import timedelta

from django.db import IntegrityError, transaction
from django.test import TestCase
from django.utils import timezone

from accounts.models import Business
from table_context.models import (
    GuestOAuthAuthorizationCode,
    GuestOAuthAuthorizationTransaction,
    Table,
    TableHandoffCode,
    TableQrCredential,
    TableSession,
)


class GuestOAuthAuthorizationRecordTests(TestCase):
    def setUp(self):
        now = timezone.now()
        business = Business.objects.create(name="Guest OAuth Records Tenant")
        table = Table.objects.create(business=business, label="OAUTH-01")
        qr = TableQrCredential.objects.create(
            table=table,
            token_digest="1" * 64,
            key_version="test-v1",
            issued_at=now,
        )
        session = TableSession.objects.create(
            qr_credential=qr,
            expires_at=now + timedelta(minutes=10),
        )
        self.handoff = TableHandoffCode.objects.create(
            table_session=session,
            code_digest="2" * 64,
            key_version="test-v1",
            expires_at=now + timedelta(minutes=5),
        )
        self.authorization_transaction = GuestOAuthAuthorizationTransaction.objects.create(
            state_digest="3" * 64,
            browser_binding_digest="4" * 64,
            client_id="guest-chatgpt",
            redirect_uri="https://chatgpt.com/aip/eathub/callback",
            code_challenge="A" * 43,
            scope="guest.menu.read",
            resource="https://mcp.eathub.test",
            expires_at=now + timedelta(minutes=5),
        )

    def _create_code(self, digest="5" * 64):
        return GuestOAuthAuthorizationCode.objects.create(
            authorization_transaction=self.authorization_transaction,
            handoff_code=self.handoff,
            code_digest=digest,
            client_id=self.authorization_transaction.client_id,
            redirect_uri=self.authorization_transaction.redirect_uri,
            code_challenge=self.authorization_transaction.code_challenge,
            scope=self.authorization_transaction.scope,
            resource=self.authorization_transaction.resource,
            expires_at=timezone.now() + timedelta(minutes=2),
        )

    def test_code_persists_only_digest_and_references_bound_handoff(self):
        record = self._create_code()
        self.assertEqual(record.code_digest, "5" * 64)
        self.assertEqual(record.handoff_code_id, self.handoff.pk)
        self.assertEqual(record.authorization_transaction_id, self.authorization_transaction.pk)
        self.assertFalse(hasattr(record, "raw_code"))
        self.assertFalse(hasattr(record, "raw_handoff_code"))

    def test_authorization_transaction_and_handoff_can_each_back_only_one_code(self):
        self._create_code()
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                GuestOAuthAuthorizationCode.objects.create(
                    authorization_transaction=self.authorization_transaction,
                    handoff_code=self.handoff,
                    code_digest="6" * 64,
                    client_id="guest-chatgpt",
                    redirect_uri="https://chatgpt.com/aip/eathub/callback",
                    code_challenge="A" * 43,
                    scope="guest.menu.read",
                    resource="https://mcp.eathub.test",
                    expires_at=timezone.now() + timedelta(minutes=2),
                )

    def test_authorization_code_digest_is_unique(self):
        self._create_code()
        other_txn = GuestOAuthAuthorizationTransaction.objects.create(
            state_digest="7" * 64,
            browser_binding_digest="8" * 64,
            client_id="guest-chatgpt",
            redirect_uri="https://chatgpt.com/aip/eathub/callback",
            code_challenge="B" * 43,
            scope="guest.menu.read",
            resource="https://mcp.eathub.test",
            expires_at=timezone.now() + timedelta(minutes=5),
        )
        other_handoff = TableHandoffCode.objects.create(
            table_session=TableSession.objects.create(
                qr_credential=self.handoff.table_session.qr_credential,
                expires_at=timezone.now() + timedelta(minutes=10),
            ),
            code_digest="9" * 64,
            key_version="test-v1",
            expires_at=timezone.now() + timedelta(minutes=5),
        )
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                GuestOAuthAuthorizationCode.objects.create(
                    authorization_transaction=other_txn,
                    handoff_code=other_handoff,
                    code_digest="5" * 64,
                    client_id=other_txn.client_id,
                    redirect_uri=other_txn.redirect_uri,
                    code_challenge=other_txn.code_challenge,
                    scope=other_txn.scope,
                    resource=other_txn.resource,
                    expires_at=timezone.now() + timedelta(minutes=2),
                )
