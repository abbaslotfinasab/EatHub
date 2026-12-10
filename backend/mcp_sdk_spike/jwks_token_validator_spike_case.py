"""Cryptographic tests for the configured JWKS access-token validator."""
from __future__ import annotations

import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import jwt
from cryptography.hazmat.primitives.asymmetric import rsa

from mcp_sdk_spike.jwks_token_validator import (
    JwksAccessTokenValidator,
    JwksValidationConfig,
)
from mcp_sdk_spike.token_validation_contract import (
    AccessTokenValidationError,
    TokenPrincipalKind,
)


class FakeActivityChecker:
    def __init__(self, *, active=True, error=None):
        self.active = active
        self.error = error
        self.calls = []

    def is_active(self, **kwargs):
        self.calls.append(kwargs)
        if self.error is not None:
            raise self.error
        return self.active


class FakeJwksClient:
    def __init__(self, keys):
        self.keys = keys
        self.lookups = []

    def get_signing_key_from_jwt(self, token):
        kid = jwt.get_unverified_header(token).get("kid")
        self.lookups.append(kid)
        key = self.keys.get(kid)
        if key is None:
            raise jwt.PyJWKClientError("unknown key")
        return SimpleNamespace(key=key)


class JwksAccessTokenValidatorTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime.now(timezone.utc).replace(microsecond=0)
        self.issuer = "https://identity.example.test/"
        self.audience = "https://api.eathub.example/mcp"
        self.private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        self.public_key = self.private_key.public_key()
        self.jwks = FakeJwksClient({"key-1": self.public_key})
        self.config = JwksValidationConfig(
            issuer=self.issuer,
            audience=self.audience,
            jwks_url="https://identity.example.test/.well-known/jwks.json",
        )
        self.validator = JwksAccessTokenValidator(config=self.config, jwks_client=self.jwks)

    def claims(self, **overrides):
        values = {
            "iss": self.issuer,
            "sub": "opaque-guest-subject",
            "aud": [self.audience, "https://other.example.test/api"],
            "iat": int(self.now.timestamp()),
            "nbf": int((self.now - timedelta(seconds=1)).timestamp()),
            "exp": int((self.now + timedelta(minutes=5)).timestamp()),
            "client_id": "chatgpt-mcp-client",
            "azp": "chatgpt-mcp-client",
            "scope": "eathub:menu:read",
            "principal_kind": "anonymous_customer",
            "table_session_id": "42",
            "jti": "opaque-token-reference",
        }
        values.update(overrides)
        return values

    def token(self, *, claims=None, key=None, kid="key-1", algorithm="RS256", typ="at+jwt"):
        headers = {"kid": kid, "typ": typ}
        signing_key = key or self.private_key
        return jwt.encode(
            self.claims() if claims is None else claims,
            signing_key,
            algorithm=algorithm,
            headers=headers,
        )

    def validate(self, token):
        return self.validator.validate_access_token(
            bearer_token=token,
            expected_issuer=self.issuer,
            expected_audience=self.audience,
        )

    def assert_untrusted(self, token):
        with self.assertRaises(AccessTokenValidationError):
            self.validate(token)

    def test_valid_guest_access_token_projects_minimal_trusted_claims(self):
        token = self.validate(self.token())
        self.assertEqual(token.principal_kind, TokenPrincipalKind.ANONYMOUS_CUSTOMER)
        self.assertEqual(token.table_session_id, "42")
        self.assertEqual(token.audience, self.audience)
        self.assertEqual(token.client_id, "chatgpt-mcp-client")
        self.assertEqual(token.scopes, frozenset({"eathub:menu:read"}))
        rendered = repr(token)
        self.assertNotIn("opaque-guest-subject", rendered)
        self.assertNotIn("42", rendered)
        self.assertNotIn("opaque-token-reference", rendered)

    def test_rejects_wrong_issuer_and_wrong_resource_audience(self):
        self.assert_untrusted(self.token(claims=self.claims(iss="https://attacker.example/")))
        self.assert_untrusted(self.token(claims=self.claims(aud="https://other.example.test/api")))

    def test_rejects_expired_and_not_yet_valid_tokens(self):
        self.assert_untrusted(self.token(claims=self.claims(
            exp=int((self.now - timedelta(minutes=1)).timestamp())
        )))
        self.assert_untrusted(self.token(claims=self.claims(
            nbf=int((self.now + timedelta(minutes=2)).timestamp())
        )))

    def test_rejects_excessive_token_lifetime(self):
        self.assert_untrusted(self.token(claims=self.claims(
            exp=int((self.now + timedelta(hours=2)).timestamp())
        )))

    def test_rejects_wrong_access_token_type_and_algorithm(self):
        self.assert_untrusted(self.token(typ="JWT"))
        unsigned = jwt.encode(self.claims(), key="", algorithm="none", headers={"kid": "key-1", "typ": "at+jwt"})
        self.assert_untrusted(unsigned)

    def test_rejects_signature_from_untrusted_key(self):
        other_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        self.assert_untrusted(self.token(key=other_key))

    def test_rejects_unknown_jwks_key_id(self):
        self.assert_untrusted(self.token(kid="not-in-jwks"))

    def test_rejects_client_identity_confusion(self):
        self.assert_untrusted(self.token(claims=self.claims(azp="different-client")))
        self.assert_untrusted(self.token(claims=self.claims(client_id="")))

    def test_rejects_guest_without_session_binding_and_member_with_binding(self):
        self.assert_untrusted(self.token(claims=self.claims(table_session_id=None)))
        member_claims = self.claims(
            principal_kind="restaurant_member",
            table_session_id="42",
        )
        self.assert_untrusted(self.token(claims=member_claims))

    def test_rejects_noncanonical_or_out_of_range_guest_session_ids(self):
        for session_id in ("", "0", "00", "042", "-1", "+42", "４２", "9223372036854775808"):
            with self.subTest(session_id=session_id):
                self.assert_untrusted(self.token(claims=self.claims(table_session_id=session_id)))

    def test_supports_jwks_key_rotation_for_new_kid(self):
        next_private = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        self.jwks.keys["key-2"] = next_private.public_key()
        rotated = self.token(key=next_private, kid="key-2")
        validated = self.validate(rotated)
        self.assertEqual(validated.table_session_id, "42")
        self.assertIn("key-2", self.jwks.lookups)

    def test_rejects_configuration_that_weakens_jwt_profile(self):
        with self.assertRaises(ValueError):
            JwksValidationConfig(
                issuer=self.issuer,
                audience=self.audience,
                jwks_url="http://identity.example.test/jwks.json",
            )
        with self.assertRaises(ValueError):
            JwksValidationConfig(
                issuer="http://identity.example.test/",
                audience=self.audience,
                jwks_url="https://identity.example.test/jwks.json",
            )
        with self.assertRaises(ValueError):
            JwksValidationConfig(
                issuer=self.issuer,
                audience=self.audience,
                jwks_url="https://identity.example.test/jwks.json",
                allowed_algorithms=frozenset({"none"}),
            )
        with self.assertRaises(ValueError):
            JwksValidationConfig(
                issuer=self.issuer,
                audience=self.audience,
                jwks_url="https://identity.example.test/jwks.json",
                accepted_token_types=frozenset({"JWT"}),
            )


    def test_online_activity_check_runs_for_member_only_after_jwt_validation(self):
        checker = FakeActivityChecker()
        validator = JwksAccessTokenValidator(
            config=self.config,
            jwks_client=self.jwks,
            activity_checker=checker,
            activity_check_issuer=self.issuer,
        )
        member_token = self.token(claims=self.claims(
            principal_kind="restaurant_member",
            table_session_id=None,
        ))
        validated = validator.validate_access_token(
            bearer_token=member_token,
            expected_issuer=self.issuer,
            expected_audience=self.audience,
        )
        self.assertEqual(validated.principal_kind, TokenPrincipalKind.RESTAURANT_MEMBER)
        self.assertEqual(len(checker.calls), 1)
        self.assertEqual(checker.calls[0], {
            "bearer_token": member_token,
            "expected_client_id": "chatgpt-mcp-client",
            "expected_audience": self.audience,
            "expected_scopes": frozenset({"eathub:menu:read"}),
        })

        guest_token = self.token()
        guest = validator.validate_access_token(
            bearer_token=guest_token,
            expected_issuer=self.issuer,
            expected_audience=self.audience,
        )
        self.assertEqual(guest.principal_kind, TokenPrincipalKind.ANONYMOUS_CUSTOMER)
        self.assertEqual(len(checker.calls), 1)

    def test_online_activity_check_rejects_inactive_member(self):
        checker = FakeActivityChecker(active=False)
        validator = JwksAccessTokenValidator(
            config=self.config,
            jwks_client=self.jwks,
            activity_checker=checker,
            activity_check_issuer=self.issuer,
        )
        member_token = self.token(claims=self.claims(
            principal_kind="restaurant_member",
            table_session_id=None,
        ))
        with self.assertRaises(AccessTokenValidationError):
            validator.validate_access_token(
                bearer_token=member_token,
                expected_issuer=self.issuer,
                expected_audience=self.audience,
            )
        self.assertEqual(len(checker.calls), 1)

    def test_online_activity_check_backend_errors_propagate_fail_closed(self):
        checker = FakeActivityChecker(error=RuntimeError("database unavailable"))
        validator = JwksAccessTokenValidator(
            config=self.config,
            jwks_client=self.jwks,
            activity_checker=checker,
            activity_check_issuer=self.issuer,
        )
        member_token = self.token(claims=self.claims(
            principal_kind="restaurant_member",
            table_session_id=None,
        ))
        with self.assertRaisesRegex(RuntimeError, "database unavailable"):
            validator.validate_access_token(
                bearer_token=member_token,
                expected_issuer=self.issuer,
                expected_audience=self.audience,
            )

    def test_activity_check_requires_checker_and_exact_configured_issuer(self):
        checker = FakeActivityChecker()
        with self.assertRaises(ValueError):
            JwksAccessTokenValidator(config=self.config, jwks_client=self.jwks, activity_checker=checker)
        with self.assertRaises(ValueError):
            JwksAccessTokenValidator(
                config=self.config,
                jwks_client=self.jwks,
                activity_check_issuer=self.issuer,
            )
        with self.assertRaises(ValueError):
            JwksAccessTokenValidator(
                config=self.config,
                jwks_client=self.jwks,
                activity_checker=checker,
                activity_check_issuer="https://other-issuer.example/",
            )

    def test_invalid_signature_never_reaches_online_activity_checker(self):
        checker = FakeActivityChecker()
        validator = JwksAccessTokenValidator(
            config=self.config,
            jwks_client=self.jwks,
            activity_checker=checker,
            activity_check_issuer=self.issuer,
        )
        member_token = self.token(
            key=rsa.generate_private_key(public_exponent=65537, key_size=2048),
            claims=self.claims(principal_kind="restaurant_member", table_session_id=None),
        )
        with self.assertRaises(AccessTokenValidationError):
            validator.validate_access_token(
                bearer_token=member_token,
                expected_issuer=self.issuer,
                expected_audience=self.audience,
            )
        self.assertEqual(checker.calls, [])


if __name__ == "__main__":
    unittest.main()
