from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from unittest import TestCase

import jwt
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from mcp_runtime.guest_issuance import (
    DEFAULT_MAX_LIFETIME_SECONDS,
    GUEST_CART_WRITE_SCOPE,
    GUEST_MENU_SCOPE,
    GuestTokenIssuanceError,
    build_guest_access_token_claims,
    sign_guest_access_token,
)


ISSUER = "https://guest-auth.example.test"
AUDIENCE = "https://mcp.example.test"


@dataclass(frozen=True)
class Binding:
    table_session_id: int
    expires_at: datetime


class GuestTokenClaimsTests(TestCase):
    def setUp(self):
        self.now = datetime.now(timezone.utc)
        self.binding = Binding(
            table_session_id=123,
            expires_at=self.now + timedelta(hours=2),
        )

    def build(self, binding=None, **kwargs):
        return build_guest_access_token_claims(
            self.binding if binding is None else binding,
            issuer=kwargs.pop("issuer", ISSUER),
            audience=kwargs.pop("audience", AUDIENCE),
            client_id=kwargs.pop("client_id", "chatgpt-guest-client"),
            now=kwargs.pop("now", self.now),
            **kwargs,
        )

    def test_builds_minimal_guest_claims_with_hard_bounded_lifetime(self):
        claims = self.build()

        self.assertEqual(claims.issuer, ISSUER)
        self.assertEqual(claims.audience, AUDIENCE)
        self.assertEqual(claims.client_id, "chatgpt-guest-client")
        self.assertEqual(claims.subject, "guest-table-session:123")
        self.assertEqual(claims.principal_kind, "anonymous_customer")
        self.assertEqual(claims.table_session_id, "123")
        self.assertEqual(claims.scopes, frozenset({GUEST_MENU_SCOPE}))
        self.assertEqual(
            claims.expires_at,
            self.now + timedelta(seconds=DEFAULT_MAX_LIFETIME_SECONDS),
        )
        self.assertTrue(claims.token_id)
        self.assertNotEqual(self.build().token_id, claims.token_id)
        self.assertFalse(hasattr(claims, "refresh_token"))
        self.assertFalse(hasattr(claims, "business_id"))
        self.assertFalse(hasattr(claims, "table_id"))
        self.assertFalse(hasattr(claims, "bearer_credential"))

    def test_cart_write_scope_is_explicit_opt_in_and_keeps_menu_scope(self):
        claims = self.build(include_cart_write_scope=True)
        self.assertEqual(claims.scopes, frozenset({GUEST_MENU_SCOPE, GUEST_CART_WRITE_SCOPE}))

    def test_cart_write_scope_flag_must_be_boolean(self):
        with self.assertRaises(GuestTokenIssuanceError):
            self.build(include_cart_write_scope="true")

    def test_token_expiry_is_capped_by_session_expiry(self):
        short_binding = Binding(123, self.now + timedelta(seconds=45))
        claims = self.build(short_binding)
        self.assertEqual(claims.expires_at, short_binding.expires_at)

    def test_expired_session_binding_is_rejected(self):
        expired = Binding(123, self.now - timedelta(seconds=1))
        with self.assertRaises(GuestTokenIssuanceError):
            self.build(expired)

    def test_claims_dataclass_rejects_malformed_direct_construction(self):
        claims = self.build()
        invalid_values = (
            {"table_session_id": 123},
            {"table_session_id": ""},
            {"table_session_id": "0"},
            {"table_session_id": "9223372036854775808"},
            {"token_id": ""},
            {"token_id": "x" * 257},
            {"issued_at": datetime(2026, 12, 11, 12, 0)},
            {"scopes": {"eathub:menu:search"}},
            {"scopes": frozenset({"eathub:menu:search", "eathub:mcp:write"})},
        )
        from dataclasses import replace

        for changes in invalid_values:
            with self.subTest(changes=changes):
                with self.assertRaises(ValueError):
                    replace(claims, **changes)

    def test_invalid_session_identifiers_are_rejected(self):
        for value in (0, -1, True, "123", None):
            with self.subTest(value=value):
                with self.assertRaises(GuestTokenIssuanceError):
                    self.build(Binding(value, self.now + timedelta(minutes=5)))

    def test_naive_or_missing_expiry_is_rejected(self):
        with self.assertRaises(GuestTokenIssuanceError):
            self.build(Binding(123, datetime(2026, 12, 11, 13, 0)))
        with self.assertRaises(GuestTokenIssuanceError):
            self.build(object())

    def test_naive_issuance_time_is_rejected(self):
        with self.assertRaises(GuestTokenIssuanceError):
            self.build(now=datetime(2026, 12, 11, 12, 0))

    def test_lifetime_configuration_is_strictly_bounded(self):
        for value in (0, -1, 901, True, 1.5):
            with self.subTest(value=value):
                with self.assertRaises(GuestTokenIssuanceError):
                    self.build(max_lifetime_seconds=value)

    def test_issuer_and_audience_must_be_valid_https_identifiers(self):
        for field, value in (
            ("issuer", "http://auth.example.test"),
            ("issuer", "https://user:pass@auth.example.test"),
            ("audience", "https://mcp.example.test/path?query=1"),
            ("audience", "https://mcp.example.test:99999"),
        ):
            with self.subTest(field=field, value=value):
                with self.assertRaises(GuestTokenIssuanceError):
                    self.build(**{field: value})

    def test_client_identity_is_required(self):
        with self.assertRaises(GuestTokenIssuanceError):
            self.build(client_id=" ")



class GuestTokenSigningTests(TestCase):
    def setUp(self):
        self.now = datetime.now(timezone.utc)
        self.binding = Binding(
            table_session_id=123,
            expires_at=self.now + timedelta(hours=2),
        )

    def build(self, *, include_cart_write_scope=False):
        return build_guest_access_token_claims(
            self.binding,
            issuer=ISSUER,
            audience=AUDIENCE,
            client_id="chatgpt-guest-client",
            now=self.now,
            include_cart_write_scope=include_cart_write_scope,
        )

    def test_signed_guest_jwt_round_trips_through_runtime_jwks_validator(self):
        from types import SimpleNamespace

        from mcp_runtime.jwks_validator import (
            JwksAccessTokenValidator,
            JwksValidationConfig,
        )
        from mcp_runtime.token_contract import TokenPrincipalKind

        key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        private_pem = key.private_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PrivateFormat.PKCS8,
            encryption_algorithm=serialization.NoEncryption(),
        ).decode("ascii")
        public_pem = key.public_key().public_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PublicFormat.SubjectPublicKeyInfo,
        )
        claims = self.build(include_cart_write_scope=True)
        token = sign_guest_access_token(
            claims,
            private_key_pem=private_pem,
            key_id="guest-signing-key-2026-01",
        )

        class StaticJwksResolver:
            def get_signing_key_from_jwt(self, supplied_token):
                header = jwt.get_unverified_header(supplied_token)
                if header.get("kid") != "guest-signing-key-2026-01":
                    raise AssertionError("Unexpected signing key ID.")
                return SimpleNamespace(key=public_pem)

        validator = JwksAccessTokenValidator(
            config=JwksValidationConfig(
                issuer=ISSUER,
                audience=AUDIENCE,
                jwks_url="https://guest-auth.example.test/.well-known/jwks.json",
                leeway_seconds=0,
            ),
            jwks_client=StaticJwksResolver(),
        )
        validated = validator.validate_access_token(
            bearer_token=token,
            expected_issuer=ISSUER,
            expected_audience=AUDIENCE,
        )

        self.assertEqual(validated.principal_kind, TokenPrincipalKind.ANONYMOUS_CUSTOMER)
        self.assertEqual(validated.table_session_id, "123")
        self.assertEqual(validated.subject, "guest-table-session:123")
        self.assertEqual(validated.client_id, "chatgpt-guest-client")
        self.assertEqual(
            validated.scopes,
            frozenset({GUEST_MENU_SCOPE, GUEST_CART_WRITE_SCOPE}),
        )
        self.assertLessEqual(
            (validated.expires_at - validated.issued_at).total_seconds(),
            DEFAULT_MAX_LIFETIME_SECONDS,
        )

        mismatched_payload = {
            "iss": claims.issuer,
            "aud": claims.audience,
            "sub": "guest-table-session:999",
            "client_id": claims.client_id,
            "principal_kind": claims.principal_kind,
            "table_session_id": claims.table_session_id,
            "iat": int(claims.issued_at.timestamp()),
            "exp": int(claims.expires_at.timestamp()),
            "jti": claims.token_id,
            "scope": GUEST_MENU_SCOPE,
        }
        mismatched_token = jwt.encode(
            mismatched_payload,
            private_pem,
            algorithm="RS256",
            headers={"typ": "at+jwt", "kid": "guest-signing-key-2026-01"},
        )
        from mcp_runtime.token_contract import AccessTokenValidationError

        with self.assertRaises(AccessTokenValidationError):
            validator.validate_access_token(
                bearer_token=mismatched_token,
                expected_issuer=ISSUER,
                expected_audience=AUDIENCE,
            )

    def test_signer_rejects_missing_key_and_invalid_key_id(self):
        claims = self.build()
        for key, key_id in (("", "key-1"), ("not-a-private-key", "key-1"), ("unused", "")):
            with self.subTest(key=key, key_id=key_id), self.assertRaises(GuestTokenIssuanceError):
                sign_guest_access_token(
                    claims,
                    private_key_pem=key,
                    key_id=key_id,
                )
