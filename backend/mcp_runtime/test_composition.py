from datetime import datetime, timezone
from unittest import TestCase

import jwt

from mcp_runtime.composition import build_access_token_validator
from mcp_runtime.token_contract import (
    AccessTokenValidationError,
    TokenPrincipalKind,
    ValidatedAccessToken,
)


MEMBER_ISSUER = "https://member.example.test"
GUEST_ISSUER = "https://guest.example.test"
AUDIENCE = "https://mcp.example.test"


class FakeValidator:
    def __init__(self, issuer):
        self.issuer = issuer

    def validate_access_token(self, *, bearer_token, expected_issuer, expected_audience):
        now = datetime.now(timezone.utc)
        return ValidatedAccessToken(
            issuer=self.issuer,
            subject="member-123",
            audience=expected_audience,
            client_id="registered-client",
            principal_kind=TokenPrincipalKind.RESTAURANT_MEMBER,
            scopes=frozenset({"eathub:mcp:read"}),
            issued_at=now,
            expires_at=now.replace(year=now.year + 1),
            token_id="token-123",
            key_id="test-signing-key",
        )


class FakeGuestValidator(FakeValidator):
    def validate_access_token(self, *, bearer_token, expected_issuer, expected_audience):
        now = datetime.now(timezone.utc)
        return ValidatedAccessToken(
            issuer=self.issuer,
            subject="guest-table-session:42",
            audience=expected_audience,
            client_id="registered-client",
            principal_kind=TokenPrincipalKind.ANONYMOUS_CUSTOMER,
            table_session_id="42",
            scopes=frozenset({"eathub:menu:search"}),
            issued_at=now,
            expires_at=now.replace(year=now.year + 1),
            token_id="guest-token-123",
            key_id="guest-test-signing-key",
        )


class FakeDotChecker:
    def __init__(self, active=True):
        self.active = active
        self.calls = []

    def is_active(
        self, *, bearer_token, expected_client_id, expected_audience, expected_scopes, expected_key_id
    ):
        self.calls.append(
            (bearer_token, expected_client_id, expected_audience, expected_scopes, expected_key_id)
        )
        return self.active


class McpRuntimeCompositionTests(TestCase):
    def setUp(self):
        self.validators = {
            MEMBER_ISSUER: FakeValidator(MEMBER_ISSUER),
            GUEST_ISSUER: FakeGuestValidator(GUEST_ISSUER),
        }
        self.checker = FakeDotChecker()

    def _bearer(self, issuer):
        return jwt.encode({"iss": issuer}, "test-only-secret", algorithm="HS256")

    def test_member_issuer_is_routed_through_dot_adapter(self):
        validator = build_access_token_validator(
            validators_by_issuer=self.validators,
            member_issuer=MEMBER_ISSUER,
                guest_issuers=frozenset({GUEST_ISSUER}),
                dot_activity_checker=self.checker,
        )
        bearer = self._bearer(MEMBER_ISSUER)

        result = validator.validate_access_token(
            bearer_token=bearer,
            expected_issuer=None,
            expected_audience=AUDIENCE,
        )

        self.assertEqual(result.issuer, MEMBER_ISSUER)
        self.assertEqual(
            self.checker.calls,
            [(bearer, "registered-client", AUDIENCE, frozenset({"eathub:mcp:read"}), "test-signing-key")],
        )

    def test_guest_issuer_is_composed_without_member_dot_lookup(self):
        validator = build_access_token_validator(
            validators_by_issuer=self.validators,
            member_issuer=MEMBER_ISSUER,
                guest_issuers=frozenset({GUEST_ISSUER}),
                dot_activity_checker=self.checker,
        )

        result = validator.validate_access_token(
            bearer_token=self._bearer(GUEST_ISSUER),
            expected_issuer=None,
            expected_audience=AUDIENCE,
        )

        self.assertEqual(result.issuer, GUEST_ISSUER)
        self.assertEqual(result.principal_kind, TokenPrincipalKind.ANONYMOUS_CUSTOMER)
        self.assertEqual(result.table_session_id, "42")
        self.assertEqual(self.checker.calls, [])

    def test_inactive_dot_record_fails_closed(self):
        self.checker.active = False
        validator = build_access_token_validator(
            validators_by_issuer=self.validators,
            member_issuer=MEMBER_ISSUER,
                guest_issuers=frozenset({GUEST_ISSUER}),
                dot_activity_checker=self.checker,
        )

        with self.assertRaises(AccessTokenValidationError):
            validator.validate_access_token(
                bearer_token=self._bearer(MEMBER_ISSUER),
                expected_issuer=None,
                expected_audience=AUDIENCE,
            )

    def test_missing_member_issuer_validator_is_rejected_at_composition(self):
        with self.assertRaises(ValueError):
            build_access_token_validator(
                validators_by_issuer={GUEST_ISSUER: self.validators[GUEST_ISSUER]},
                member_issuer=MEMBER_ISSUER,
                guest_issuers=frozenset({GUEST_ISSUER}),
                dot_activity_checker=self.checker,
            )

    def test_unclassified_trusted_issuer_is_rejected_at_composition(self):
        unknown = "https://unclassified.example.test"
        validators = {**self.validators, unknown: FakeGuestValidator(unknown)}
        with self.assertRaises(ValueError):
            build_access_token_validator(
                validators_by_issuer=validators,
                member_issuer=MEMBER_ISSUER,
                guest_issuers=frozenset({GUEST_ISSUER}),
                dot_activity_checker=self.checker,
            )

    def test_member_issuer_cannot_be_classified_as_guest(self):
        with self.assertRaises(ValueError):
            build_access_token_validator(
                validators_by_issuer=self.validators,
                member_issuer=MEMBER_ISSUER,
                guest_issuers=frozenset({MEMBER_ISSUER, GUEST_ISSUER}),
                dot_activity_checker=self.checker,
            )

    def test_missing_dot_checker_is_rejected_at_composition(self):
        with self.assertRaises(ValueError):
            build_access_token_validator(
                validators_by_issuer=self.validators,
                member_issuer=MEMBER_ISSUER,
                guest_issuers=frozenset({GUEST_ISSUER}),
                dot_activity_checker=None,
            )
