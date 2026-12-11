"""Tests for the member issuer's mandatory online revocation gate."""
import unittest
from datetime import datetime, timedelta, timezone

from mcp_sdk_spike.member_revocation_gate import (
    DotActivityCheckerAdapter,
    MemberRevocationAwareValidator,
)
from mcp_sdk_spike.token_validation_contract import (
    AccessTokenValidationError,
    TokenPrincipalKind,
    ValidatedAccessToken,
)


MEMBER_ISSUER = "https://auth.eathub.example/"


def projection(*, issuer=MEMBER_ISSUER, kind=TokenPrincipalKind.RESTAURANT_MEMBER):
    now = datetime.now(timezone.utc)
    return ValidatedAccessToken(
        issuer=issuer,
        subject="opaque-subject",
        audience="https://api.eathub.example/mcp",
        client_id="mcp-client",
        principal_kind=kind,
        scopes=frozenset({"eathub:mcp:read"}),
        issued_at=now,
        expires_at=now + timedelta(minutes=5),
        table_session_id=(
            "123" if kind == TokenPrincipalKind.ANONYMOUS_CUSTOMER else None
        ),
    )


class Delegate:
    def __init__(self, value):
        self.value = value
        self.calls = []

    def validate_access_token(self, **kwargs):
        self.calls.append(kwargs)
        return self.value


class Checker:
    def __init__(self, result=True, error=None):
        self.result = result
        self.error = error
        self.calls = []

    def is_active(self, **kwargs):
        self.calls.append(kwargs)
        if self.error:
            raise self.error
        return self.result


class DotSignatureChecker:
    def __init__(self, result=True):
        self.result = result
        self.calls = []

    def is_active(self, **kwargs):
        self.calls.append(kwargs)
        return self.result


class MemberRevocationAwareValidatorTests(unittest.TestCase):
    def setUp(self):
        self.token = projection()
        self.delegate = Delegate(self.token)
        self.checker = Checker()
        self.validator = MemberRevocationAwareValidator(
            delegate=self.delegate,
            member_issuer=MEMBER_ISSUER,
            activity_checker=self.checker,
        )

    def validate(self):
        return self.validator.validate_access_token(
            bearer_token="opaque-bearer",
            expected_issuer=MEMBER_ISSUER,
            expected_audience="https://api.eathub.example/mcp",
        )

    def test_member_requires_online_active_check_after_crypto_validation(self):
        result = self.validate()
        self.assertIs(result, self.token)
        self.assertEqual(len(self.delegate.calls), 1)
        self.assertEqual(len(self.checker.calls), 1)
        self.assertEqual(self.checker.calls[0], {
            "bearer_token": "opaque-bearer",
            "client_id": "mcp-client",
            "audience": "https://api.eathub.example/mcp",
            "scopes": frozenset({"eathub:mcp:read"}),
        })

    def test_revoked_member_is_rejected(self):
        self.checker.result = False
        with self.assertRaises(AccessTokenValidationError):
            self.validate()
        self.assertEqual(len(self.checker.calls), 1)

    def test_checker_outage_fails_closed(self):
        self.checker.error = RuntimeError("database unavailable")
        with self.assertRaises(AccessTokenValidationError):
            self.validate()
        self.assertEqual(len(self.checker.calls), 1)

    def test_guest_issuer_does_not_call_dot_checker(self):
        self.delegate.value = projection(
            issuer="https://guest-provider.example/",
            kind=TokenPrincipalKind.ANONYMOUS_CUSTOMER,
        )
        self.assertIs(self.validate(), self.delegate.value)
        self.assertEqual(self.checker.calls, [])

    def test_other_member_provider_does_not_call_dot_checker(self):
        self.delegate.value = projection(issuer="https://other-member-idp.example/")
        self.assertIs(self.validate(), self.delegate.value)
        self.assertEqual(self.checker.calls, [])

    def test_dot_issuer_cannot_masquerade_as_guest(self):
        self.delegate.value = projection(kind=TokenPrincipalKind.ANONYMOUS_CUSTOMER)
        with self.assertRaises(AccessTokenValidationError):
            self.validate()
        self.assertEqual(self.checker.calls, [])

    def test_requires_exact_https_member_issuer(self):
        for issuer in ("", "http://auth.eathub.example/", "https://"):
            with self.subTest(issuer=issuer):
                with self.assertRaises(ValueError):
                    MemberRevocationAwareValidator(
                        delegate=self.delegate,
                        member_issuer=issuer,
                        activity_checker=self.checker,
                    )

    def test_dot_adapter_maps_protocol_arguments_to_dot_signature(self):
        dot_checker = DotSignatureChecker()
        adapter = DotActivityCheckerAdapter(checker=dot_checker)
        result = adapter.is_active(
            bearer_token="opaque-bearer",
            client_id="mcp-client",
            audience="https://api.eathub.example/mcp",
            scopes=frozenset({"eathub:mcp:read"}),
        )
        self.assertTrue(result)
        self.assertEqual(dot_checker.calls, [{
            "bearer_token": "opaque-bearer",
            "expected_client_id": "mcp-client",
            "expected_audience": "https://api.eathub.example/mcp",
            "expected_scopes": frozenset({"eathub:mcp:read"}),
        }])


if __name__ == "__main__":
    unittest.main()
