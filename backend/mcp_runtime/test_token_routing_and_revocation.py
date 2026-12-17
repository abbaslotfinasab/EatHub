from datetime import datetime, timezone
from unittest import TestCase

import jwt

from mcp_runtime.issuer_router import IssuerRoutingAccessTokenValidator
from mcp_runtime.revocation import MemberRevocationAwareValidator
from mcp_runtime.token_contract import (
    AccessTokenValidationError,
    TokenPrincipalKind,
    ValidatedAccessToken,
)


ISSUER = "https://auth.example.test/o"
AUDIENCE = "https://mcp.example.test"
GUEST_ISSUER = "https://guest-auth.example.test/o"


def validated_token(issuer=ISSUER, principal_kind=TokenPrincipalKind.RESTAURANT_MEMBER):
    now = datetime.now(timezone.utc)
    return ValidatedAccessToken(
        issuer=issuer,
        subject="member-123",
        audience=AUDIENCE,
        client_id="registered-client",
        principal_kind=principal_kind,
        table_session_id=(
            "42" if principal_kind == TokenPrincipalKind.ANONYMOUS_CUSTOMER else None
        ),
        scopes=frozenset({"eathub:mcp:read"}),
        issued_at=now,
        expires_at=now.replace(year=now.year + 1),
        token_id="token-123",
        key_id="managed-key-1",
    )


class FakeValidator:
    def __init__(self, result=None, error=None):
        self.result = result or validated_token()
        self.error = error
        self.calls = []

    def validate_access_token(self, *, bearer_token, expected_issuer, expected_audience):
        self.calls.append((bearer_token, expected_issuer, expected_audience))
        if self.error:
            raise self.error
        return self.result


class FakeActivityChecker:
    def __init__(self, active=True, error=None):
        self.active = active
        self.error = error
        self.calls = []

    def is_active(self, *, bearer_token, client_id, audience, scopes, key_id):
        self.calls.append((bearer_token, client_id, audience, scopes, key_id))
        if self.error:
            raise self.error
        return self.active


class RuntimeIssuerRouterTests(TestCase):
    def test_routes_only_by_unverified_issuer_to_fixed_validator_and_rechecks_result(self):
        validator = FakeValidator()
        router = IssuerRoutingAccessTokenValidator(validators_by_issuer={ISSUER: validator})
        bearer = jwt.encode({"iss": ISSUER}, "test-only-secret", algorithm="HS256")

        result = router.validate_access_token(
            bearer_token=bearer,
            expected_issuer=None,
            expected_audience=AUDIENCE,
        )

        self.assertEqual(result.issuer, ISSUER)
        self.assertEqual(validator.calls, [(bearer, ISSUER, AUDIENCE)])

    def test_unknown_issuer_fails_without_network_discovery(self):
        validator = FakeValidator()
        router = IssuerRoutingAccessTokenValidator(validators_by_issuer={ISSUER: validator})
        bearer = jwt.encode({"iss": "https://attacker.example"}, "test-only-secret", algorithm="HS256")

        with self.assertRaises(AccessTokenValidationError):
            router.validate_access_token(
                bearer_token=bearer,
                expected_issuer=None,
                expected_audience=AUDIENCE,
            )
        self.assertEqual(validator.calls, [])

    def test_router_rejects_a_validator_projection_for_another_issuer(self):
        validator = FakeValidator(result=validated_token("https://other.example"))
        router = IssuerRoutingAccessTokenValidator(validators_by_issuer={ISSUER: validator})
        bearer = jwt.encode({"iss": ISSUER}, "test-only-secret", algorithm="HS256")

        with self.assertRaises(AccessTokenValidationError):
            router.validate_access_token(
                bearer_token=bearer,
                expected_issuer=None,
                expected_audience=AUDIENCE,
            )


class RuntimeMemberRevocationTests(TestCase):
    def test_member_token_requires_online_activity(self):
        delegate = FakeValidator()
        checker = FakeActivityChecker(active=True)
        validator = MemberRevocationAwareValidator(
            delegate=delegate,
            member_issuer=ISSUER, guest_issuers=frozenset({GUEST_ISSUER}), activity_checker=checker,
        )

        result = validator.validate_access_token(
            bearer_token="opaque-to-this-layer",
            expected_issuer=ISSUER,
            expected_audience=AUDIENCE,
        )

        self.assertEqual(result.issuer, ISSUER)
        self.assertEqual(len(checker.calls), 1)


    def test_member_token_without_verified_key_id_is_rejected_before_activity_lookup(self):
        delegate = FakeValidator(result=validated_token())
        delegate.result = ValidatedAccessToken(
            issuer=ISSUER,
            subject="member-123",
            audience=AUDIENCE,
            client_id="registered-client",
            principal_kind=TokenPrincipalKind.RESTAURANT_MEMBER,
            scopes=frozenset({"eathub:mcp:read"}),
            issued_at=datetime.now(timezone.utc),
            expires_at=datetime.now(timezone.utc).replace(year=datetime.now(timezone.utc).year + 1),
            token_id="token-no-kid",
        )
        checker = FakeActivityChecker(active=True)
        validator = MemberRevocationAwareValidator(
            delegate=delegate, member_issuer=ISSUER,
            guest_issuers=frozenset({GUEST_ISSUER}), activity_checker=checker,
        )
        with self.assertRaises(AccessTokenValidationError):
            validator.validate_access_token(
                bearer_token="opaque-to-this-layer",
                expected_issuer=ISSUER,
                expected_audience=AUDIENCE,
            )
        self.assertEqual(checker.calls, [])

    def test_revoked_member_token_is_rejected(self):
        delegate = FakeValidator()
        checker = FakeActivityChecker(active=False)
        validator = MemberRevocationAwareValidator(
            delegate=delegate,
            member_issuer=ISSUER, guest_issuers=frozenset({GUEST_ISSUER}), activity_checker=checker,
        )

        with self.assertRaises(AccessTokenValidationError):
            validator.validate_access_token(
                bearer_token="opaque-to-this-layer",
                expected_issuer=ISSUER,
                expected_audience=AUDIENCE,
            )

    def test_revocation_backend_outage_fails_closed(self):
        delegate = FakeValidator()
        checker = FakeActivityChecker(error=RuntimeError("database unavailable"))
        validator = MemberRevocationAwareValidator(
            delegate=delegate,
            member_issuer=ISSUER, guest_issuers=frozenset({GUEST_ISSUER}), activity_checker=checker,
        )

        with self.assertRaises(AccessTokenValidationError):
            validator.validate_access_token(
                bearer_token="opaque-to-this-layer",
                expected_issuer=ISSUER,
                expected_audience=AUDIENCE,
            )

    def test_member_issuer_rejects_anonymous_principal(self):
        delegate = FakeValidator(
            result=validated_token(principal_kind=TokenPrincipalKind.ANONYMOUS_CUSTOMER)
        )
        checker = FakeActivityChecker(active=True)
        validator = MemberRevocationAwareValidator(
            delegate=delegate, member_issuer=ISSUER, guest_issuers=frozenset({GUEST_ISSUER}), activity_checker=checker
        )

        with self.assertRaises(AccessTokenValidationError):
            validator.validate_access_token(
                bearer_token="opaque-to-this-layer",
                expected_issuer=ISSUER,
                expected_audience=AUDIENCE,
            )
        self.assertEqual(checker.calls, [])

    def test_guest_issuer_rejects_restaurant_member_principal(self):
        guest = validated_token(
            issuer=GUEST_ISSUER,
            principal_kind=TokenPrincipalKind.RESTAURANT_MEMBER,
        )
        delegate = FakeValidator(result=guest)
        checker = FakeActivityChecker(active=True)
        validator = MemberRevocationAwareValidator(
            delegate=delegate, member_issuer=ISSUER, guest_issuers=frozenset({GUEST_ISSUER}), activity_checker=checker
        )

        with self.assertRaises(AccessTokenValidationError):
            validator.validate_access_token(
                bearer_token="opaque-guest-token",
                expected_issuer=GUEST_ISSUER,
                expected_audience=AUDIENCE,
            )
        self.assertEqual(checker.calls, [])

    def test_unconfigured_non_member_issuer_is_rejected_even_with_guest_principal(self):
        guest = validated_token(
            issuer="https://unconfigured.example.test",
            principal_kind=TokenPrincipalKind.ANONYMOUS_CUSTOMER,
        )
        delegate = FakeValidator(result=guest)
        checker = FakeActivityChecker(active=True)
        validator = MemberRevocationAwareValidator(
            delegate=delegate, member_issuer=ISSUER,
            guest_issuers=frozenset({GUEST_ISSUER}), activity_checker=checker
        )
        with self.assertRaises(AccessTokenValidationError):
            validator.validate_access_token(
                bearer_token="opaque-unknown-token",
                expected_issuer="https://unconfigured.example.test",
                expected_audience=AUDIENCE,
            )
        self.assertEqual(checker.calls, [])

    def test_guest_token_does_not_use_member_revocation_checker(self):
        now = datetime.now(timezone.utc)
        guest = ValidatedAccessToken(
            issuer="https://guest-auth.example.test/o",
            subject="guest-session",
            audience=AUDIENCE,
            client_id="registered-client",
            principal_kind=TokenPrincipalKind.ANONYMOUS_CUSTOMER,
            scopes=frozenset({"eathub:mcp:read"}),
            issued_at=now,
            expires_at=now.replace(year=now.year + 1),
            table_session_id="123",
            token_id="guest-token",
        )
        delegate = FakeValidator(result=guest)
        checker = FakeActivityChecker(active=True)
        validator = MemberRevocationAwareValidator(
            delegate=delegate,
            member_issuer=ISSUER, guest_issuers=frozenset({GUEST_ISSUER}), activity_checker=checker,
        )

        validator.validate_access_token(
            bearer_token="opaque-guest-token",
            expected_issuer="https://guest-auth.example.test/o",
            expected_audience=AUDIENCE,
        )
        self.assertEqual(checker.calls, [])
