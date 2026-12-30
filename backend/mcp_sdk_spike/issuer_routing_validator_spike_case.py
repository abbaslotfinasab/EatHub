"""Security tests for explicit multi-issuer routing and member-only revocation."""
import unittest
from datetime import datetime, timedelta, timezone

import jwt

from mcp_sdk_spike.issuer_routing_validator import IssuerRoutingAccessTokenValidator
from mcp_sdk_spike.member_revocation_gate import MemberRevocationAwareValidator
from mcp_sdk_spike.oauth_context_authenticator import OAuthMcpContextAuthenticator
from mcp_sdk_spike.token_validation_contract import (
    AccessTokenValidationError,
    TokenPrincipalKind,
    ValidatedAccessToken,
)

MEMBER = "https://member.identity.example.test"
GUEST = "https://guest.identity.example.test"
AUDIENCE = "https://api.eathub.example"
NOW = datetime(2026, 12, 7, 12, 0, tzinfo=timezone.utc)


def projection(issuer, kind):
    return ValidatedAccessToken(
        issuer=issuer,
        subject="opaque-subject",
        audience=AUDIENCE,
        client_id="mcp-client",
        principal_kind=kind,
        scopes=frozenset({"menu:read"}),
        issued_at=NOW,
        expires_at=NOW + timedelta(minutes=5),
        table_session_id="42" if kind == TokenPrincipalKind.ANONYMOUS_CUSTOMER else None,
    )


def bearer(issuer):
    # The router may inspect this unverified issuer only to select a fixed
    # validator. The fake downstream validators stand in for issuer-pinned
    # cryptographic adapters and assert the exact issuer/audience contract.
    return jwt.encode({"iss": issuer}, "routing-fixture-only", algorithm="HS256")


class IssuerValidator:
    def __init__(self, issuer, result):
        self.issuer = issuer
        self.result = result
        self.calls = []

    def validate_access_token(self, *, bearer_token, expected_issuer, expected_audience):
        self.calls.append((bearer_token, expected_issuer, expected_audience))
        if expected_issuer != self.issuer or expected_audience != AUDIENCE:
            raise AccessTokenValidationError("issuer profile mismatch")
        return self.result


class ActivityChecker:
    def __init__(self, result=True, error=None):
        self.result = result
        self.error = error
        self.calls = []

    def is_active(self, **kwargs):
        self.calls.append(kwargs)
        if self.error:
            raise self.error
        return self.result


class PrincipalResolver:
    def __init__(self):
        self.calls = []

    def resolve(self, **kwargs):
        self.calls.append(kwargs)
        return type("Resolved", (), {
            "execution": type("Execution", (), {"channel": "mcp"})(),
            "client_id": kwargs["principal"].client_id,
            "oauth_scopes": kwargs["principal"].oauth_scopes,
        })()


class GuestResolver:
    def __init__(self):
        self.calls = []

    def resolve(self, **kwargs):
        self.calls.append(kwargs)
        return type("Resolved", (), {
            "execution": type("Execution", (), {"channel": "mcp", "actor_type": "anonymous_customer"})(),
            "client_id": kwargs["token"].client_id,
            "oauth_scopes": kwargs["token"].scopes,
        })()


class MultiIssuerRoutingTests(unittest.TestCase):
    def setUp(self):
        self.member_projection = projection(MEMBER, TokenPrincipalKind.RESTAURANT_MEMBER)
        self.guest_projection = projection(GUEST, TokenPrincipalKind.ANONYMOUS_CUSTOMER)
        self.member_validator = IssuerValidator(MEMBER, self.member_projection)
        self.guest_validator = IssuerValidator(GUEST, self.guest_projection)
        self.router = IssuerRoutingAccessTokenValidator(validators_by_issuer={
            MEMBER: self.member_validator,
            GUEST: self.guest_validator,
        })

    def test_routes_only_to_the_matching_preconfigured_validator(self):
        self.assertIs(
            self.router.validate_access_token(
                bearer_token=bearer(MEMBER), expected_issuer=None, expected_audience=AUDIENCE,
            ),
            self.member_projection,
        )
        self.assertIs(
            self.router.validate_access_token(
                bearer_token=bearer(GUEST), expected_issuer=None, expected_audience=AUDIENCE,
            ),
            self.guest_projection,
        )
        self.assertEqual(self.member_validator.calls[0][1:], (MEMBER, AUDIENCE))
        self.assertEqual(self.guest_validator.calls[0][1:], (GUEST, AUDIENCE))

    def test_unlisted_issuer_is_rejected_without_calling_any_provider(self):
        with self.assertRaises(AccessTokenValidationError):
            self.router.validate_access_token(
                bearer_token=bearer("https://attacker.example"),
                expected_issuer=None, expected_audience=AUDIENCE,
            )
        self.assertEqual(self.member_validator.calls, [])
        self.assertEqual(self.guest_validator.calls, [])

    def test_router_rejects_projection_whose_verified_issuer_disagrees(self):
        mismatch = IssuerValidator(
            MEMBER, projection("https://attacker.example", TokenPrincipalKind.RESTAURANT_MEMBER)
        )
        router = IssuerRoutingAccessTokenValidator(validators_by_issuer={MEMBER: mismatch})
        with self.assertRaises(AccessTokenValidationError):
            router.validate_access_token(
                bearer_token=bearer(MEMBER), expected_issuer=None, expected_audience=AUDIENCE,
            )

    def test_member_revocation_gate_checks_member_only_and_fails_closed(self):
        checker = ActivityChecker()
        gated = MemberRevocationAwareValidator(
            delegate=self.router, member_issuer=MEMBER, activity_checker=checker,
        )
        gated.validate_access_token(
            bearer_token=bearer(MEMBER), expected_issuer=None, expected_audience=AUDIENCE,
        )
        gated.validate_access_token(
            bearer_token=bearer(GUEST), expected_issuer=None, expected_audience=AUDIENCE,
        )
        self.assertEqual(len(checker.calls), 1)
        self.assertEqual(checker.calls[0]["client_id"], "mcp-client")
        checker.result = False
        with self.assertRaises(AccessTokenValidationError):
            gated.validate_access_token(
                bearer_token=bearer(MEMBER), expected_issuer=None, expected_audience=AUDIENCE,
            )

    def test_authenticator_resolves_member_and_guest_with_distinct_issuers(self):
        checker = ActivityChecker()
        gated = MemberRevocationAwareValidator(
            delegate=self.router, member_issuer=MEMBER, activity_checker=checker,
        )
        principal_resolver = PrincipalResolver()
        guest_resolver = GuestResolver()
        authenticator = OAuthMcpContextAuthenticator(
            token_validator=gated,
            principal_resolver=principal_resolver,
            guest_context_resolver=guest_resolver,
            trusted_issuers=frozenset({MEMBER, GUEST}),
            expected_audience=AUDIENCE,
            allowed_client_ids_by_issuer={
                MEMBER: frozenset({"mcp-client"}),
                GUEST: frozenset({"mcp-client"}),
            },
        )
        common = {
            "business_selector": "business-1",
            "request_id": "request-1",
            "correlation_id": "correlation-1",
            "disclosure_purpose": "restaurant_operations",
        }
        authenticator.authenticate(bearer_token=bearer(MEMBER), **common)
        authenticator.authenticate(bearer_token=bearer(GUEST), **common)
        self.assertEqual(len(principal_resolver.calls), 1)
        self.assertEqual(len(guest_resolver.calls), 1)
        self.assertEqual(len(checker.calls), 1)  # guest token bypasses the member-only DOT checker
        self.assertEqual(guest_resolver.calls[0]["token"].issuer, GUEST)

    def test_router_requires_explicit_fixed_https_profiles(self):
        with self.assertRaises(ValueError):
            IssuerRoutingAccessTokenValidator(validators_by_issuer={})
        for bad in ("http://member.example", "https://", "https://user:pass@member.example"):
            with self.subTest(issuer=bad), self.assertRaises(ValueError):
                IssuerRoutingAccessTokenValidator(validators_by_issuer={bad: self.member_validator})


if __name__ == "__main__":
    unittest.main()
