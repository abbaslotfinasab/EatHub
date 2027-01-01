from datetime import datetime, timedelta, timezone
from unittest import TestCase
from unittest.mock import Mock

from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.hazmat.primitives import serialization

from mcp_oauth_server.config import load_issuer_config
from mcp_oauth_server.guest_issuer import GuestOAuthExchangeError, issue_guest_access_token
from table_context.services import OAuthGuestSessionBinding


class GuestOAuthIssuerTests(TestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        private = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        pem = private.private_bytes(
            serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
        cls.config = load_issuer_config({
            "MCP_OAUTH_ISSUER": "https://auth.eathub.test/oauth/guest",
            "MCP_OAUTH_RESOURCE_AUDIENCE": "https://mcp.eathub.test",
            "MCP_OAUTH_SIGNING_PRIVATE_KEY": pem,
            "MCP_OAUTH_SIGNING_KEY_ID": "guest-test-key",
            "MCP_OAUTH_SIGNING_ALGORITHM": "RS256",
            "MCP_OAUTH_ACCESS_TOKEN_TTL_SECONDS": 600,
        })
        cls.key = cls.config.signing_key
        cls.now = datetime(2026, 12, 30, 12, 0, tzinfo=timezone.utc)

    def _issue(self, consumer, code="a" * 32, **overrides):
        values = {
            "client_id": "guest-chatgpt",
            "allowed_client_ids": frozenset({"guest-chatgpt"}),
            "redirect_uri": "https://chatgpt.com/aip/eathub/callback",
            "code_verifier": "v" * 43,
            "issuer_config": self.config,
            "signing_key_loader": lambda: self.key,
            "handoff_consumer": consumer,
            "now": self.now,
        }
        values.update(overrides)
        return issue_guest_access_token(code, **values)

    def test_consumes_pkce_bound_handoff_and_returns_only_short_lived_bearer(self):
        consumer = Mock(return_value=OAuthGuestSessionBinding(
            table_session_id=42, expires_at=self.now + timedelta(minutes=3)
        ))
        response = self._issue(consumer)
        self.assertEqual(response.token_type, "Bearer")
        self.assertEqual(response.expires_in, 180)
        self.assertTrue(response.access_token)
        consumer.assert_called_once_with(
            "a" * 32,
            client_id="guest-chatgpt",
            redirect_uri="https://chatgpt.com/aip/eathub/callback",
            code_verifier="v" * 43,
        )
        self.assertFalse(hasattr(response, "refresh_token"))
        self.assertFalse(hasattr(response, "table_session_id"))
        self.assertFalse(hasattr(response, "handoff_code"))

    def test_expiry_is_capped_by_session_and_configured_lifetime(self):
        consumer = Mock(return_value=OAuthGuestSessionBinding(
            table_session_id=42, expires_at=self.now + timedelta(minutes=20)
        ))
        response = self._issue(consumer, "b" * 32)
        self.assertEqual(response.expires_in, 600)

    def test_unregistered_client_is_rejected_before_handoff_consumption(self):
        consumer = Mock()
        with self.assertRaises(GuestOAuthExchangeError):
            self._issue(
                consumer, "c" * 32, client_id="unregistered",
                allowed_client_ids=frozenset({"guest-chatgpt"}),
            )
        consumer.assert_not_called()

    def test_failed_signing_does_not_make_handoff_reusable(self):
        consumer = Mock(return_value=OAuthGuestSessionBinding(
            table_session_id=42, expires_at=self.now + timedelta(minutes=3)
        ))
        with self.assertRaises(GuestOAuthExchangeError):
            self._issue(
                consumer, "d" * 32,
                signing_key_loader=lambda: (_ for _ in ()).throw(RuntimeError("key unavailable")),
            )
        consumer.assert_called_once()

    def test_missing_verifier_is_rejected_before_handoff_consumption(self):
        consumer = Mock()
        with self.assertRaises(GuestOAuthExchangeError):
            self._issue(consumer, "e" * 32, code_verifier="")
        consumer.assert_not_called()

    def test_invalid_handoff_is_rejected_without_consumer_call(self):
        consumer = Mock()
        with self.assertRaises(GuestOAuthExchangeError):
            self._issue(consumer, "not-a-handoff")
        consumer.assert_not_called()
