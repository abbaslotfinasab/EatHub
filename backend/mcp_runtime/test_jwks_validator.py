from unittest import TestCase

import jwt

from mcp_runtime.jwks_validator import (
    JwksAccessTokenValidator,
    JwksValidationConfig,
)
from mcp_runtime.token_contract import AccessTokenValidationError


ISSUER = "https://auth.example.test/o"
AUDIENCE = "https://mcp.example.test"
JWKS_URL = "https://auth.example.test/o/jwks"


class NeverResolveKey:
    def get_signing_key_from_jwt(self, token):
        raise AssertionError("Untrusted token must be rejected before key lookup.")


class RuntimeJwksValidatorTests(TestCase):
    def _validator(self):
        return JwksAccessTokenValidator(
            config=JwksValidationConfig(
                issuer=ISSUER,
                audience=AUDIENCE,
                jwks_url=JWKS_URL,
                leeway_seconds=0,
            ),
            jwks_client=NeverResolveKey(),
        )

    def test_rejects_hmac_algorithm_before_key_lookup(self):
        token = jwt.encode({"iss": ISSUER}, "test-only-secret", algorithm="HS256")
        with self.assertRaises(AccessTokenValidationError):
            self._validator().validate_access_token(
                bearer_token=token,
                expected_issuer=ISSUER,
                expected_audience=AUDIENCE,
            )

    def test_rejects_wrong_token_type_before_key_lookup(self):
        token = jwt.encode(
            {"iss": ISSUER},
            "test-only-secret",
            algorithm="HS256",
            headers={"typ": "JWT", "kid": "untrusted"},
        )
        with self.assertRaises(AccessTokenValidationError):
            self._validator().validate_access_token(
                bearer_token=token,
                expected_issuer=ISSUER,
                expected_audience=AUDIENCE,
            )

    def test_rejects_missing_or_mismatched_trust_configuration(self):
        validator = self._validator()
        token = "not-a-jwt"
        with self.assertRaises(AccessTokenValidationError):
            validator.validate_access_token(
                bearer_token=token,
                expected_issuer="https://other.example",
                expected_audience=AUDIENCE,
            )
        with self.assertRaises(AccessTokenValidationError):
            validator.validate_access_token(
                bearer_token=token,
                expected_issuer=ISSUER,
                expected_audience="https://other.example",
            )

    def test_rejects_oversized_bearer_before_decode(self):
        with self.assertRaises(AccessTokenValidationError):
            self._validator().validate_access_token(
                bearer_token="x" * 16385,
                expected_issuer=ISSUER,
                expected_audience=AUDIENCE,
            )

    def test_configuration_rejects_symmetric_algorithms(self):
        with self.assertRaises(ValueError):
            JwksValidationConfig(
                issuer=ISSUER,
                audience=AUDIENCE,
                jwks_url=JWKS_URL,
                allowed_algorithms=frozenset({"HS256"}),
            )

    def test_configuration_rejects_http_jwks_endpoint(self):
        with self.assertRaises(ValueError):
            JwksValidationConfig(
                issuer=ISSUER,
                audience=AUDIENCE,
                jwks_url="http://auth.example.test/jwks",
            )

    def test_configuration_rejects_non_https_resource_audience(self):
        with self.assertRaises(ValueError):
            JwksValidationConfig(
                issuer=ISSUER,
                audience="http://mcp.example.test",
                jwks_url=JWKS_URL,
            )

    def test_configuration_rejects_credentials_and_fragments_in_jwks_url(self):
        for url in (
            "https://user:pass@auth.example.test/jwks",
            "https://auth.example.test/jwks#fragment",
            "https://auth.example.test:99999/jwks",
        ):
            with self.subTest(url=url), self.assertRaises(ValueError):
                JwksValidationConfig(
                    issuer=ISSUER,
                    audience=AUDIENCE,
                    jwks_url=url,
                )
