from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from unittest import TestCase

from mcp_runtime.guest_issuance import (
    DEFAULT_MAX_LIFETIME_SECONDS,
    GUEST_MENU_SCOPE,
    GuestTokenIssuanceError,
    build_guest_access_token_claims,
)


ISSUER = "https://guest-auth.example.test"
AUDIENCE = "https://mcp.example.test"


@dataclass(frozen=True)
class Binding:
    table_session_id: int
    expires_at: datetime


class GuestTokenClaimsTests(TestCase):
    def setUp(self):
        self.now = datetime(2026, 12, 11, 12, 0, tzinfo=timezone.utc)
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
