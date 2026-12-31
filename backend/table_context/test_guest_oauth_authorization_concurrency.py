from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Barrier

from django.db import connection, connections
from django.test import TransactionTestCase, skipUnlessDBFeature, override_settings
from django.utils import timezone

from accounts.models import Business
from table_context.models import (
    GuestOAuthAuthorizationCode,
    GuestOAuthAuthorizationTransaction,
    Table,
    TableHandoffCode,
    TableSession,
)
from table_context.services import (
    TableContextInvalid,
    bind_handoff_for_guest_oauth,
    issue_guest_oauth_authorization_code,
    issue_qr_credential,
    redeem_guest_oauth_authorization_code,
    resolve_qr_token,
)


@override_settings(
    TABLE_CONTEXT_HMAC_KEYS={"v1": "k" * 32},
    TABLE_CONTEXT_ACTIVE_HMAC_KEY_VERSION="v1",
)
class GuestOAuthAuthorizationConcurrencyTests(TransactionTestCase):
    reset_sequences = True

    def setUp(self):
        now = timezone.now()
        business = Business.objects.create(name="Guest OAuth Concurrent Tenant")
        table = Table.objects.create(business=business, label="OAUTH-RACE")
        qr = issue_qr_credential(business_id=business.pk, table_id=table.pk)
        self.resolved = resolve_qr_token(qr.raw_token)
        self.client_id = "guest-chatgpt"
        self.redirect_uri = "https://chatgpt.com/aip/eathub/callback"
        self.verifier = "v" * 43
        import base64
        import hashlib
        self.challenge = base64.urlsafe_b64encode(
            hashlib.sha256(self.verifier.encode("ascii")).digest()
        ).rstrip(b"=").decode("ascii")
        self.state = "concurrent-state"
        self.browser_secret = "b" * 43
        self.transaction = GuestOAuthAuthorizationTransaction.objects.create(
            state_digest=hashlib.sha256(self.state.encode("utf-8")).hexdigest(),
            browser_binding_digest=hashlib.sha256(self.browser_secret.encode("ascii")).hexdigest(),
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
        self.authorization_code = issue_guest_oauth_authorization_code(
            self.transaction.pk,
            self.resolved.handoff_code,
            raw_state=self.state,
            browser_binding_secret=self.browser_secret,
        )

    @skipUnlessDBFeature("has_select_for_update")
    def test_two_simultaneous_redemptions_can_consume_code_only_once(self):
        barrier = Barrier(2)

        def redeem():
            connections.close_all()
            try:
                barrier.wait(timeout=10)
                redeem_guest_oauth_authorization_code(
                    self.authorization_code,
                    client_id=self.client_id,
                    redirect_uri=self.redirect_uri,
                    code_verifier=self.verifier,
                )
                return "redeemed"
            except TableContextInvalid:
                return "rejected"
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as pool:
            outcomes = list(pool.map(lambda _index: redeem(), range(2)))

        self.assertCountEqual(outcomes, ["redeemed", "rejected"])
        code = GuestOAuthAuthorizationCode.objects.get(
            authorization_transaction=self.transaction
        )
        transaction_record = GuestOAuthAuthorizationTransaction.objects.get(
            pk=self.transaction.pk
        )
        session = TableSession.objects.get(pk=self.resolved.table_session_id)
        handoff = TableHandoffCode.objects.get(table_session=session)
        self.assertIsNotNone(code.consumed_at)
        self.assertIsNotNone(transaction_record.completed_at)
        self.assertIsNotNone(handoff.consumed_at)
        self.assertIsNotNone(session.session_token_digest)
