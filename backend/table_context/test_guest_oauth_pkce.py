import base64
import hashlib
from datetime import timedelta

from django.test import TestCase, override_settings
from django.utils import timezone

from accounts.models import Business
from table_context.models import Table, TableHandoffCode, TableSession
from table_context.services import (
    TableContextInvalid,
    bind_handoff_for_guest_oauth,
    consume_handoff_for_oauth,
    issue_qr_credential,
    resolve_qr_token,
)


@override_settings(
    TABLE_CONTEXT_HMAC_KEYS={"v1": "k" * 32},
    TABLE_CONTEXT_ACTIVE_HMAC_KEY_VERSION="v1",
)
class GuestOAuthPkceBindingTests(TestCase):
    def setUp(self):
        self.business = Business.objects.create(name="Guest OAuth PKCE Test")
        self.table = Table.objects.create(business=self.business, label="T-01")
        qr = issue_qr_credential(business_id=self.business.pk, table_id=self.table.pk)
        self.resolution = resolve_qr_token(qr.raw_token)
        self.code = self.resolution.handoff_code
        self.client_id = "guest-chatgpt"
        self.redirect_uri = "https://chatgpt.com/aip/eathub/callback"
        self.verifier = "v" * 43
        self.challenge = base64.urlsafe_b64encode(
            hashlib.sha256(self.verifier.encode("ascii")).digest()
        ).rstrip(b"=").decode("ascii")

    def _bind(self):
        return bind_handoff_for_guest_oauth(
            self.code,
            client_id=self.client_id,
            redirect_uri=self.redirect_uri,
            code_challenge=self.challenge,
        )

    def test_s256_binding_then_exchange_consumes_handoff_once(self):
        self.assertTrue(self._bind())
        binding = consume_handoff_for_oauth(
            self.code,
            client_id=self.client_id,
            redirect_uri=self.redirect_uri,
            code_verifier=self.verifier,
        )
        self.assertEqual(binding.table_session_id, self.resolution.table_session_id)
        self.assertLessEqual(binding.expires_at, self.resolution.session_expires_at)
        handoff = TableHandoffCode.objects.get(table_session_id=binding.table_session_id)
        self.assertIsNotNone(handoff.consumed_at)
        session = TableSession.objects.get(pk=binding.table_session_id)
        self.assertIsNotNone(session.session_token_digest)
        with self.assertRaises(TableContextInvalid):
            consume_handoff_for_oauth(
                self.code,
                client_id=self.client_id,
                redirect_uri=self.redirect_uri,
                code_verifier=self.verifier,
            )

    def test_wrong_verifier_client_or_redirect_does_not_consume_handoff(self):
        self._bind()
        for values in (
            {"code_verifier": "w" * 43},
            {"code_verifier": self.verifier, "client_id": "another-client"},
            {"code_verifier": self.verifier, "redirect_uri": "https://attacker.example/callback"},
        ):
            args = {
                "client_id": self.client_id,
                "redirect_uri": self.redirect_uri,
                "code_verifier": self.verifier,
            }
            args.update(values)
            with self.subTest(values=values), self.assertRaises(TableContextInvalid):
                consume_handoff_for_oauth(self.code, **args)
        handoff = TableHandoffCode.objects.get(table_session_id=self.resolution.table_session_id)
        self.assertIsNone(handoff.consumed_at)
        self.assertIsNone(TableSession.objects.get(pk=self.resolution.table_session_id).session_token_digest)

        valid = consume_handoff_for_oauth(
            self.code,
            client_id=self.client_id,
            redirect_uri=self.redirect_uri,
            code_verifier=self.verifier,
        )
        self.assertEqual(valid.table_session_id, self.resolution.table_session_id)

    def test_handoff_cannot_be_bound_to_a_second_oauth_transaction(self):
        self._bind()
        with self.assertRaises(TableContextInvalid):
            bind_handoff_for_guest_oauth(
                self.code,
                client_id=self.client_id,
                redirect_uri="https://another-client.example/callback",
                code_challenge=self.challenge,
            )

    def test_expired_session_cannot_exchange_even_with_valid_pkce(self):
        self._bind()
        TableSession.objects.filter(pk=self.resolution.table_session_id).update(
            expires_at=timezone.now() - timedelta(seconds=1)
        )
        with self.assertRaises(TableContextInvalid):
            consume_handoff_for_oauth(
                self.code,
                client_id=self.client_id,
                redirect_uri=self.redirect_uri,
                code_verifier=self.verifier,
            )

    def test_invalid_challenge_and_non_https_redirect_are_rejected(self):
        with self.assertRaises(TableContextInvalid):
            bind_handoff_for_guest_oauth(
                self.code,
                client_id=self.client_id,
                redirect_uri=self.redirect_uri,
                code_challenge="plain",
            )
        with self.assertRaises(TableContextInvalid):
            bind_handoff_for_guest_oauth(
                self.code,
                client_id=self.client_id,
                redirect_uri="http://chatgpt.com/callback",
                code_challenge=self.challenge,
            )
