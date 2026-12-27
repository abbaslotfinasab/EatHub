import base64
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock

import jwt
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.test import override_settings

from mcp_oauth_server.persisted_keys import (
    load_active_signing_key_from_store,
    load_published_public_signing_keys_from_store,
)
from mcp_oauth_server.signing import build_jwks
from mcp_runtime.guest_issuer_service import issue_guest_access_token
from mcp_runtime.guest_issuance import GuestTokenIssuanceError, GUEST_MENU_SCOPE
from mcp_runtime.jwks_validator import JwksAccessTokenValidator, JwksValidationConfig
from mcp_signing_keys.services import activate_signing_key, stage_signing_key


ISSUER = "https://guest-auth.example.test/oauth/"
AUDIENCE = "https://mcp.example.test/v1/"
CLIENT_ID = "chatgpt-guest-client"
KEY_ID = "guest-persisted-test-key"
ROOT_KEY = base64.b64encode(b"guest-test-root-key-material-32b").decode("ascii")


@dataclass(frozen=True)
class Binding:
    table_session_id: int
    expires_at: datetime


def _keypair():
    private = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pem = private.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    )
    numbers = private.public_key().public_numbers()
    encode = lambda value: base64.urlsafe_b64encode(
        value.to_bytes((value.bit_length() + 7) // 8, "big")
    ).rstrip(b"=").decode("ascii")
    jwk = {
        "kty": "RSA", "use": "sig", "alg": "RS256", "kid": KEY_ID,
        "n": encode(numbers.n), "e": encode(numbers.e),
    }
    return pem, jwk


@override_settings(
    MCP_SIGNING_KEYS_ROOT_KEY=ROOT_KEY,
    MCP_SIGNING_KEYS_ROOT_KEYRING_JSON="",
    MCP_SIGNING_KEYS_ACTIVE_ROOT_KEY_VERSION="",
)
class PersistedGuestIssuerIntegrationTests(TestCase):
    def setUp(self):
        self.operator = get_user_model().objects.create_user(
            email="guest-issuer-operator@example.test",
            password="unused",
            name="Guest Issuer Operator",
        )
        permission = Permission.objects.get(
            codename="manage_signing_keys",
            content_type__app_label="mcp_signing_keys",
        )
        self.operator.user_permissions.add(permission)
        pem, jwk = _keypair()
        stage_signing_key(
            actor=self.operator,
            key_id=KEY_ID,
            public_jwk=jwk,
            private_key_pem=pem,
        )
        activate_signing_key(actor=self.operator, key_id=KEY_ID)
        self.settings_values = {
            "MCP_OAUTH_GUEST_ISSUER_ENABLED": True,
            "MCP_OAUTH_GUEST_CLIENT_IDS": frozenset({CLIENT_ID}),
            "MCP_OAUTH_GUEST_ISSUER": ISSUER,
            "MCP_OAUTH_GUEST_RESOURCE_AUDIENCE": AUDIENCE,
            "MCP_OAUTH_GUEST_ACCESS_TOKEN_TTL_SECONDS": 600,
            "MCP_OAUTH_GUEST_SIGNING_KEY_ID": KEY_ID,
        }
        self.now = datetime.now(timezone.utc).replace(microsecond=0)
        self.binding = Binding(
            table_session_id=987,
            expires_at=self.now + timedelta(minutes=20),
        )

    def test_issues_and_validates_token_using_encrypted_postgres_key_and_published_jwks(self):
        handoff_consumer = Mock(return_value=self.binding)
        result = issue_guest_access_token(
            "A" * 32,
            client_id=CLIENT_ID,
            settings_values=self.settings_values,
            now=self.now,
            handoff_consumer=handoff_consumer,
        )
        handoff_consumer.assert_called_once_with("A" * 32)

        header = jwt.get_unverified_header(result.access_token)
        self.assertEqual(header["kid"], KEY_ID)
        self.assertEqual(header["typ"], "at+jwt")
        self.assertEqual(result.token_type, "Bearer")
        self.assertEqual(result.expires_in, 600)

        public_keys = load_published_public_signing_keys_from_store()
        jwks = build_jwks(public_keys)
        self.assertEqual(set(jwks["keys"][0]), {"kty", "use", "alg", "kid", "n", "e"})

        class StaticJwksResolver:
            def get_signing_key_from_jwt(self, supplied_token):
                supplied_header = jwt.get_unverified_header(supplied_token)
                match = next(
                    key for key in jwks["keys"] if key["kid"] == supplied_header["kid"]
                )
                from jwt.algorithms import RSAAlgorithm
                return SimpleNamespace(key=RSAAlgorithm.from_jwk(__import__("json").dumps(match)))

        validator = JwksAccessTokenValidator(
            config=JwksValidationConfig(
                issuer=ISSUER,
                audience=AUDIENCE,
                jwks_url="https://guest-auth.example.test/oauth/.well-known/jwks.json",
                leeway_seconds=0,
            ),
            jwks_client=StaticJwksResolver(),
        )
        principal = validator.validate_access_token(
            bearer_token=result.access_token,
            expected_issuer=ISSUER,
            expected_audience=AUDIENCE,
        )
        self.assertEqual(principal.principal_kind.value, "anonymous_customer")
        self.assertEqual(principal.table_session_id, "987")
        self.assertEqual(principal.subject, "guest-table-session:987")
        self.assertEqual(principal.client_id, CLIENT_ID)
        self.assertEqual(principal.scopes, frozenset({GUEST_MENU_SCOPE}))

        stored_key = load_active_signing_key_from_store(key_id=KEY_ID)
        self.assertEqual(stored_key.key_id, KEY_ID)

    def test_rejects_disabled_or_unregistered_client_before_consuming_handoff(self):
        consumer = Mock(return_value=self.binding)
        disabled = {**self.settings_values, "MCP_OAUTH_GUEST_ISSUER_ENABLED": False}
        with self.assertRaises(GuestTokenIssuanceError):
            issue_guest_access_token("A" * 32, client_id=CLIENT_ID, settings_values=disabled, handoff_consumer=consumer)
        with self.assertRaises(GuestTokenIssuanceError):
            issue_guest_access_token("A" * 32, client_id="attacker-client", settings_values=self.settings_values, handoff_consumer=consumer)
        consumer.assert_not_called()

    def test_rejects_missing_persisted_key_before_consuming_handoff(self):
        invalid = {**self.settings_values, "MCP_OAUTH_GUEST_SIGNING_KEY_ID": ""}
        consumer = Mock(return_value=self.binding)
        with self.assertRaises(GuestTokenIssuanceError):
            issue_guest_access_token("A" * 32, client_id=CLIENT_ID, settings_values=invalid, handoff_consumer=consumer)
        consumer.assert_not_called()

    def test_handoff_failure_does_not_return_token_or_sensitive_error(self):
        consumer = Mock(side_effect=RuntimeError("private database detail and handoff"))
        with self.assertRaisesRegex(GuestTokenIssuanceError, "could not be completed") as raised:
            issue_guest_access_token("A" * 32, client_id=CLIENT_ID, settings_values=self.settings_values, handoff_consumer=consumer)
        self.assertNotIn("private database detail", str(raised.exception))
