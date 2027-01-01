import base64
import hashlib
from datetime import timedelta

from django.test import TestCase, override_settings
from django.utils import timezone

from accounts.models import Business
from table_context.models import (
    GuestOAuthAuthorizationCode,
    GuestOAuthAuthorizationTransaction,
    Table,
    TableHandoffCode,
    TableSession,
)
from table_context.infrastructure.runtime import DjangoSecretMaterial
from table_context.services import (
    TableContextInvalid,
    bind_handoff_for_guest_oauth,
    issue_guest_oauth_authorization_code,
    redeem_guest_oauth_authorization_code,
    resolve_qr_token,
    issue_qr_credential,
)


@override_settings(
    TABLE_CONTEXT_HMAC_KEYS={"v1": "k" * 32},
    TABLE_CONTEXT_ACTIVE_HMAC_KEY_VERSION="v1",
)
class GuestOAuthAuthorizationServiceTests(TestCase):
    def setUp(self):
        now = timezone.now()
        business = Business.objects.create(name="Guest OAuth Service Tenant")
        table = Table.objects.create(business=business, label="OAUTH-SVC")
        qr = issue_qr_credential(business_id=business.pk, table_id=table.pk)
        self.resolved = resolve_qr_token(qr.raw_token)
        self.verifier = "v" * 43
        self.challenge = base64.urlsafe_b64encode(
            hashlib.sha256(self.verifier.encode("ascii")).digest()
        ).rstrip(b"=").decode("ascii")
        self.client_id = "guest-chatgpt"
        self.redirect_uri = "https://chatgpt.com/aip/eathub/callback"
        self.browser_secret = "b" * 43
        self.state = "state"
        self.transaction = GuestOAuthAuthorizationTransaction.objects.create(
            state_digest=hashlib.sha256(self.state.encode("utf-8")).hexdigest(),
            browser_binding_digest=hashlib.sha256(
                self.browser_secret.encode("ascii")
            ).hexdigest(),
            client_id=self.client_id,
            redirect_uri=self.redirect_uri,
            code_challenge=self.challenge,
            scope="guest.menu.read",
            resource="https://mcp.eathub.test",
            expires_at=now + timedelta(minutes=5),
        )
        bind_handoff_for_guest_oauth(
            self.resolved.handoff_code,
            client_id=self.client_id,
            redirect_uri=self.redirect_uri,
            code_challenge=self.challenge,
        )

    def test_issue_and_redeem_separate_authorization_code_once(self):
        raw_code = issue_guest_oauth_authorization_code(
            self.transaction.pk,
            self.resolved.handoff_code,
            raw_state=self.state,
            browser_binding_secret=self.browser_secret,
        )
        self.assertEqual(len(raw_code), 43)
        record = GuestOAuthAuthorizationCode.objects.get(
            authorization_transaction=self.transaction
        )
        self.assertIn(
            record.code_digest,
            DjangoSecretMaterial().candidates("oauth_code", raw_code),
        )
        self.assertNotEqual(record.code_digest, raw_code)
        self.assertEqual(record.handoff_code_id, TableHandoffCode.objects.get(
            table_session_id=self.resolved.table_session_id
        ).pk)

        binding = redeem_guest_oauth_authorization_code(
            raw_code,
            client_id=self.client_id,
            redirect_uri=self.redirect_uri,
            code_verifier=self.verifier,
        )
        self.assertEqual(binding.table_session_id, self.resolved.table_session_id)
        self.assertEqual(binding.expires_at, self.resolved.session_expires_at)

        record.refresh_from_db()
        self.transaction.refresh_from_db()
        session = TableSession.objects.get(pk=self.resolved.table_session_id)
        handoff = TableHandoffCode.objects.get(table_session=session)
        self.assertIsNotNone(record.consumed_at)
        self.assertIsNotNone(self.transaction.completed_at)
        self.assertIsNotNone(handoff.consumed_at)
        self.assertIsNotNone(session.session_token_digest)
        self.assertEqual(len(session.session_token_digest), 64)

        with self.assertRaises(TableContextInvalid):
            redeem_guest_oauth_authorization_code(
                raw_code,
                client_id=self.client_id,
                redirect_uri=self.redirect_uri,
                code_verifier=self.verifier,
            )

    def test_wrong_pkce_verifier_does_not_consume_authorization_or_handoff(self):
        raw_code = issue_guest_oauth_authorization_code(
            self.transaction.pk,
            self.resolved.handoff_code,
            raw_state=self.state,
            browser_binding_secret=self.browser_secret,
        )
        with self.assertRaises(TableContextInvalid):
            redeem_guest_oauth_authorization_code(
                raw_code,
                client_id=self.client_id,
                redirect_uri=self.redirect_uri,
                code_verifier="x" * 43,
            )
        record = GuestOAuthAuthorizationCode.objects.get(
            authorization_transaction=self.transaction
        )
        handoff = TableHandoffCode.objects.get(
            table_session_id=self.resolved.table_session_id
        )
        session = TableSession.objects.get(pk=self.resolved.table_session_id)
        self.assertIsNone(record.consumed_at)
        self.assertIsNone(handoff.consumed_at)
        self.assertIsNone(session.session_token_digest)

    def test_wrong_state_cannot_issue_authorization_code(self):
        with self.assertRaises(TableContextInvalid):
            issue_guest_oauth_authorization_code(
                self.transaction.pk,
                self.resolved.handoff_code,
                raw_state="attacker-controlled-state",
                browser_binding_secret=self.browser_secret,
            )
        self.assertFalse(
            GuestOAuthAuthorizationCode.objects.filter(
                authorization_transaction=self.transaction
            ).exists()
        )

    def test_wrong_browser_binding_cannot_issue_authorization_code(self):
        with self.assertRaises(TableContextInvalid):
            issue_guest_oauth_authorization_code(
                self.transaction.pk,
                self.resolved.handoff_code,
                raw_state=self.state,
                browser_binding_secret="z" * 43,
            )
        self.assertFalse(
            GuestOAuthAuthorizationCode.objects.filter(
                authorization_transaction=self.transaction
            ).exists()
        )
