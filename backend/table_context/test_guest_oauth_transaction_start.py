import hashlib
from datetime import timedelta

from django.test import TestCase
from django.utils import timezone

from table_context.guest_oauth_transactions import (
    GUEST_MENU_READ_SCOPE,
    GuestOAuthTransactionError,
    create_guest_oauth_authorization_transaction,
)
from table_context.models import GuestOAuthAuthorizationTransaction


class GuestOAuthTransactionStartTests(TestCase):
    def setUp(self):
        self.client_id = "guest-chatgpt"
        self.redirect_uri = "https://chatgpt.com/aip/eathub/callback"
        self.state = "client-state-value-123"
        self.challenge = "A" * 43
        self.resource = "https://mcp.eathub.example"
        self.browser_secret = "B" * 43
        self.registry = {self.client_id: (self.redirect_uri,)}

    def start(self, **overrides):
        values = {
            "client_id": self.client_id,
            "redirect_uri": self.redirect_uri,
            "state": self.state,
            "code_challenge": self.challenge,
            "code_challenge_method": "S256",
            "scope": GUEST_MENU_READ_SCOPE,
            "resource": self.resource,
            "registered_clients": self.registry,
            "expected_resource": self.resource,
            "browser_binding_secret_factory": lambda: self.browser_secret,
        }
        values.update(overrides)
        return create_guest_oauth_authorization_transaction(**values)

    def test_persists_only_state_and_browser_binding_digests(self):
        result = self.start()
        record = GuestOAuthAuthorizationTransaction.objects.get(pk=result.transaction_id)

        self.assertEqual(result.browser_binding_secret, self.browser_secret)
        self.assertEqual(record.state_digest, hashlib.sha256(self.state.encode()).hexdigest())
        self.assertEqual(
            record.browser_binding_digest,
            hashlib.sha256(self.browser_secret.encode("ascii")).hexdigest(),
        )
        self.assertNotEqual(record.state_digest, self.state)
        self.assertNotEqual(record.browser_binding_digest, self.browser_secret)
        self.assertEqual(record.client_id, self.client_id)
        self.assertEqual(record.redirect_uri, self.redirect_uri)
        self.assertEqual(record.code_challenge, self.challenge)
        self.assertEqual(record.scope, GUEST_MENU_READ_SCOPE)
        self.assertEqual(record.resource, self.resource)
        self.assertLessEqual(record.expires_at - timezone.now(), timedelta(minutes=5))

    def test_rejects_unregistered_client_or_non_exact_redirect(self):
        with self.assertRaises(GuestOAuthTransactionError):
            self.start(client_id="unknown-client")
        with self.assertRaises(GuestOAuthTransactionError):
            self.start(redirect_uri=self.redirect_uri + "/")

    def test_rejects_pkce_plain_scope_or_resource_escalation(self):
        with self.assertRaises(GuestOAuthTransactionError):
            self.start(code_challenge_method="plain")
        with self.assertRaises(GuestOAuthTransactionError):
            self.start(scope="guest.menu.read guest.orders.read")
        with self.assertRaises(GuestOAuthTransactionError):
            self.start(resource="https://attacker.example")

    def test_rejects_malformed_state_redirect_and_browser_secret(self):
        with self.assertRaises(GuestOAuthTransactionError):
            self.start(state="")
        with self.assertRaises(GuestOAuthTransactionError):
            self.start(redirect_uri="http://chatgpt.com/callback")
        with self.assertRaises(GuestOAuthTransactionError):
            self.start(browser_binding_secret_factory=lambda: "short")

    def test_duplicate_state_digest_fails_closed(self):
        self.start()
        with self.assertRaises(GuestOAuthTransactionError):
            self.start()
        self.assertEqual(GuestOAuthAuthorizationTransaction.objects.count(), 1)
