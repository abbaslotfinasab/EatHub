"""Contract tests for the provider-neutral MCP OAuth token boundary."""
import unittest
from datetime import datetime, timedelta, timezone

from mcp_sdk_spike.token_validation_contract import (
    OAuthScopeDeniedError,
    OAuthScopePolicy,
    OAuthScopeRequirement,
    TokenPrincipalKind,
    ValidatedAccessToken,
)


class ValidatedAccessTokenTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 12, 7, 12, 0, tzinfo=timezone.utc)

    def token(self, **overrides):
        values = {
            "issuer": "https://identity.example.test",
            "subject": "opaque-subject",
            "audience": "https://api.eathub.example",
            "client_id": "mcp-client",
            "principal_kind": TokenPrincipalKind.RESTAURANT_MEMBER,
            "scopes": frozenset({"mcp:read"}),
            "issued_at": self.now,
            "expires_at": self.now + timedelta(minutes=5),
            "token_id": "token-reference",
        }
        values.update(overrides)
        return ValidatedAccessToken(**values)

    def test_validated_projection_redacts_opaque_identifiers(self):
        rendered = repr(self.token())
        for value in (
            "https://identity.example.test",
            "opaque-subject",
            "https://api.eathub.example",
            "mcp-client",
            "token-reference",
        ):
            self.assertNotIn(value, rendered)

    def test_rejects_missing_identity_and_resource_claims(self):
        for field in ("issuer", "subject", "audience", "client_id"):
            with self.subTest(field=field):
                with self.assertRaises(ValueError):
                    self.token(**{field: " "})

    def test_rejects_mutable_or_invalid_scopes(self):
        with self.assertRaises(ValueError):
            self.token(scopes={"mcp:read"})
        with self.assertRaises(ValueError):
            self.token(scopes=frozenset({" "}))

    def test_rejects_naive_or_inverted_timestamps(self):
        with self.assertRaises(ValueError):
            self.token(issued_at=datetime(2026, 12, 7, 12, 0))
        with self.assertRaises(ValueError):
            self.token(expires_at=self.now)

    def test_guest_token_requires_canonical_table_session_binding(self):
        valid = self.token(
            principal_kind=TokenPrincipalKind.ANONYMOUS_CUSTOMER,
            table_session_id="42",
        )
        self.assertEqual(valid.principal_kind, TokenPrincipalKind.ANONYMOUS_CUSTOMER)
        self.assertEqual(valid.table_session_id, "42")

        for invalid in (None, "", "0", "042", "-42", "４２", "x" * 21):
            with self.subTest(table_session_id=invalid):
                with self.assertRaises(ValueError):
                    self.token(
                        principal_kind=TokenPrincipalKind.ANONYMOUS_CUSTOMER,
                        table_session_id=invalid,
                    )

    def test_member_token_cannot_carry_guest_session_binding(self):
        with self.assertRaises(ValueError):
            self.token(table_session_id="42")

    def test_unknown_principal_mode_is_rejected(self):
        with self.assertRaises(ValueError):
            self.token(principal_kind="anonymous_customer", table_session_id="42")

    def test_guest_session_binding_is_redacted_from_repr(self):
        rendered = repr(self.token(
            principal_kind=TokenPrincipalKind.ANONYMOUS_CUSTOMER,
            table_session_id="987654321",
        ))
        self.assertNotIn("987654321", rendered)
        self.assertIn("anonymous_customer", rendered)


class OAuthScopePolicyTests(unittest.TestCase):
    def setUp(self):
        self.policy = OAuthScopePolicy(
            requirements=(
                OAuthScopeRequirement(
                    capability_id="restaurant.menu.read",
                    required_scopes=frozenset({"menu:read"}),
                ),
                OAuthScopeRequirement(
                    capability_id="restaurant.order.submit",
                    required_scopes=frozenset({"orders:write", "orders:confirm"}),
                ),
            )
        )

    def test_read_scope_does_not_imply_write_scope(self):
        self.policy.authorize(
            capability_id="restaurant.menu.read",
            granted_scopes=frozenset({"menu:read"}),
        )
        with self.assertRaises(OAuthScopeDeniedError):
            self.policy.authorize(
                capability_id="restaurant.order.submit",
                granted_scopes=frozenset({"menu:read"}),
            )

    def test_all_required_scopes_must_be_present(self):
        with self.assertRaises(OAuthScopeDeniedError):
            self.policy.authorize(
                capability_id="restaurant.order.submit",
                granted_scopes=frozenset({"orders:write"}),
            )
        self.policy.authorize(
            capability_id="restaurant.order.submit",
            granted_scopes=frozenset({"orders:write", "orders:confirm"}),
        )

    def test_missing_policy_fails_closed(self):
        with self.assertRaises(OAuthScopeDeniedError):
            self.policy.authorize(
                capability_id="restaurant.unknown",
                granted_scopes=frozenset({"*"}),
            )

    def test_duplicate_capability_policy_is_rejected(self):
        with self.assertRaises(ValueError):
            OAuthScopePolicy(
                requirements=(
                    OAuthScopeRequirement("restaurant.menu.read", frozenset({"menu:read"})),
                    OAuthScopeRequirement("restaurant.menu.read", frozenset({"all"})),
                )
            )


if __name__ == "__main__":
    unittest.main()
