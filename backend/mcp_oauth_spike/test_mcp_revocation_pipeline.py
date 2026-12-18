"""End-to-end DOT → signed JWT → MCP issuer router → online revocation test."""
import base64
import hashlib
import importlib.util
import os
import secrets
from types import SimpleNamespace
from urllib.parse import parse_qs, urlparse
from unittest import skipUnless

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings


@skipUnless(
    importlib.util.find_spec("oauthlib") is not None
    and os.environ.get("DJANGO_SETTINGS_MODULE") == "EatHub.settings_mcp_oauth_spike",
    "OAuth provider tests run only with isolated OAuth settings",
)
class DotMcpRevocationPipelineIntegrationTests(TestCase):
    issuer = "https://auth.eathub.example/o"
    audience = "https://mcp.eathub.example"
    redirect_uri = "https://client.example.test/callback"

    @classmethod
    def setUpTestData(cls):
        from cryptography.hazmat.primitives import serialization
        from cryptography.hazmat.primitives.asymmetric import rsa
        from oauth2_provider.models import Application

        key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        cls.private_pem = key.private_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PrivateFormat.PKCS8,
            encryption_algorithm=serialization.NoEncryption(),
        ).decode("ascii")
        cls.public_pem = key.public_key().public_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PublicFormat.SubjectPublicKeyInfo,
        )
        cls.user = get_user_model().objects.create_user(
            email="mcp-revocation-member@example.test",
            password="test-only-password",
            name="MCP Revocation Test Member",
        )
        cls.application = Application.objects.create(
            name="EatHub MCP revocation pipeline integration",
            user=cls.user,
            client_type=Application.CLIENT_PUBLIC,
            authorization_grant_type=Application.GRANT_AUTHORIZATION_CODE,
            redirect_uris=cls.redirect_uri,
            # EatHub's authoritative registry requires explicit member consent;
            # keep DOT's protocol projection aligned with that policy.
            skip_authorization=False,
        )

        from mcp_oauth_server.models import OAuthClient
        cls.oauth_client = OAuthClient.objects.create(
            client_id=cls.application.client_id,
            display_name="MCP revocation integration client",
            owner=cls.user,
            environment=OAuthClient.Environment.PRODUCTION,
            status=OAuthClient.Status.ACTIVE,
            redirect_uris=[cls.redirect_uri],
            resource_audiences=[cls.audience],
            allowed_scopes=["eathub:mcp:read"],
            require_consent=True,
            dot_application=cls.application,
            created_by=cls.user,
            updated_by=cls.user,
        )

        # The runtime online gate requires the exact signing key in EatHub's registry.
        from django.utils import timezone
        from mcp_oauth_server.models import OAuthSigningKey
        from mcp_oauth_server.signing import load_active_signing_key
        from mcp_oauth_server.signing_key_encryption import encrypt_private_key

        signing_key = load_active_signing_key(
            private_key_pem=cls.private_pem,
            key_id="mcp-revocation-integration-key",
        )
        with override_settings(MCP_OAUTH_SIGNING_ENCRYPTION_KEY=base64.b64encode(b"r" * 32).decode("ascii")):
            encrypted_private_key, encryption_key_version = encrypt_private_key(
                private_key_pem=cls.private_pem,
                key_id="mcp-revocation-integration-key",
                algorithm="RS256",
            )
        OAuthSigningKey.objects.create(
            key_id="mcp-revocation-integration-key",
            algorithm="RS256",
            public_jwk=signing_key.public_jwk,
            encrypted_private_key=encrypted_private_key,
            encryption_key_version=encryption_key_version,
            status=OAuthSigningKey.Status.ACTIVE,
            created_by=cls.user,
            activated_by=cls.user,
            activated_at=timezone.now(),
        )

    def setUp(self):
        self.client.force_login(self.user)
        self._signing_settings = override_settings(
            MCP_OAUTH_JWT_ISSUER=self.issuer,
            MCP_OAUTH_JWT_RESOURCE_AUDIENCE=self.audience,
            MCP_OAUTH_JWT_PRIVATE_KEY=self.private_pem,
            MCP_OAUTH_JWT_KEY_ID="mcp-revocation-integration-key",
            MCP_OAUTH_JWT_ALGORITHM="RS256",
            MCP_OAUTH_SIGNING_ENCRYPTION_KEY=base64.b64encode(b"r" * 32).decode("ascii"),
            MCP_OAUTH_CLIENT_ENABLED={self.application.client_id: True},
            MCP_OAUTH_CLIENT_SCOPE_POLICY={self.application.client_id: ("eathub:mcp:read",)},
        )
        self._signing_settings.enable()
        self.addCleanup(self._signing_settings.disable)

    @staticmethod
    def _pkce_pair():
        verifier = secrets.token_urlsafe(64)
        digest = hashlib.sha256(verifier.encode("ascii")).digest()
        challenge = base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")
        return verifier, challenge

    def _issue_member_bearer(self):
        params = {
            "response_type": "code",
            "client_id": self.application.client_id,
            "redirect_uri": self.redirect_uri,
            "scope": "eathub:mcp:read",
            "state": "mcp-revocation-state",
            "resource": self.audience,
        }
        verifier, challenge = self._pkce_pair()
        params["code_challenge"] = challenge
        params["code_challenge_method"] = "S256"
        consent = self.client.get("/o/authorize/", params)
        self.assertEqual(
            consent.status_code, 200,
            consent.content.decode("utf-8", errors="replace"),
        )
        authorization = self.client.post(
            "/o/authorize/", {**params, "allow": "Authorize"}
        )
        self.assertEqual(
            authorization.status_code, 302,
            authorization.content.decode("utf-8", errors="replace"),
        )
        callback = urlparse(authorization["Location"])
        self.assertEqual(f"{callback.scheme}://{callback.netloc}{callback.path}", self.redirect_uri)
        code = parse_qs(callback.query)["code"][0]
        self.assertEqual(parse_qs(callback.query).get("state"), ["mcp-revocation-state"])

        response = self.client.post(
            "/o/token/",
            {
                "grant_type": "authorization_code",
                "code": code,
                "redirect_uri": self.redirect_uri,
                "client_id": self.application.client_id,
                "code_verifier": verifier,
                "resource": self.audience,
            },
        )
        self.assertEqual(response.status_code, 200, response.content.decode("utf-8", errors="replace"))
        payload = response.json()
        self.assertEqual(payload["token_type"].lower(), "bearer")
        return payload["access_token"]

    def test_real_dot_jwt_is_rejected_after_revocation_before_principal_resolution(self):
        from oauth2_provider.models import AccessToken, revoke_access_token

        from mcp_runtime.composition import build_access_token_validator
        from mcp_runtime.dot_activity import DotAccessTokenActivityChecker
        from mcp_runtime.jwks_validator import JwksAccessTokenValidator, JwksValidationConfig
        from mcp_runtime.token_contract import AccessTokenValidationError
        from mcp_sdk_spike.oauth_context_authenticator import OAuthMcpContextAuthenticator
        from mcp_sdk_spike.token_validation_contract import (
            TokenPrincipalKind as SpikeTokenPrincipalKind,
            ValidatedAccessToken as SpikeValidatedAccessToken,
        )

        bearer = self._issue_member_bearer()

        # Exercise the production-runtime adapter against the real DOT model,
        # not only a mocked manager. This verifies DOT's checksum/resource/scope
        # storage contract and immediate visibility of row deletion on revoke.
        from mcp_runtime.dot_activity import DotAccessTokenActivityChecker as RuntimeDotActivityChecker

        runtime_dot_checker = RuntimeDotActivityChecker()
        runtime_check_args = {
            "bearer_token": bearer,
            "expected_client_id": self.application.client_id,
            "expected_audience": self.audience,
            "expected_scopes": frozenset({"eathub:mcp:read"}),
            "expected_key_id": "mcp-revocation-integration-key",
        }
        self.assertTrue(runtime_dot_checker.is_active(**runtime_check_args))

        class StaticJwksResolver:
            def get_signing_key_from_jwt(inner_self, token):
                return SimpleNamespace(key=self.public_pem)

        crypto_validator = JwksAccessTokenValidator(
            config=JwksValidationConfig(
                issuer=self.issuer,
                audience=self.audience,
                jwks_url="https://auth.eathub.example/o/jwks",
                leeway_seconds=0,
            ),
            jwks_client=StaticJwksResolver(),
        )
        # Exercise the exact runtime composition: fixed issuer routing,
        # runtime RFC 9068/JWKS validation, and mandatory online DOT activity.
        runtime_validator = build_access_token_validator(
            validators_by_issuer={self.issuer: crypto_validator},
            member_issuer=self.issuer,
            guest_issuers=frozenset(),
            dot_activity_checker=runtime_dot_checker,
        )

        class SpikeAuthenticatorContractAdapter:
            """Bridge the isolated spike's legacy contract to the runtime contract."""

            def validate_access_token(
                inner_self, *, bearer_token, expected_issuer, expected_audience
            ):
                validated = runtime_validator.validate_access_token(
                    bearer_token=bearer_token,
                    expected_issuer=expected_issuer,
                    expected_audience=expected_audience,
                )
                return SpikeValidatedAccessToken(
                    issuer=validated.issuer,
                    subject=validated.subject,
                    audience=validated.audience,
                    client_id=validated.client_id,
                    principal_kind=SpikeTokenPrincipalKind(validated.principal_kind.value),
                    scopes=validated.scopes,
                    issued_at=validated.issued_at,
                    expires_at=validated.expires_at,
                    table_session_id=validated.table_session_id,
                    token_id=validated.token_id,
                )

        gated_validator = SpikeAuthenticatorContractAdapter()

        class PrincipalResolver:
            def __init__(self):
                self.calls = []

            def resolve(inner_self, **kwargs):
                inner_self.calls.append(kwargs)
                principal = kwargs["principal"]
                return SimpleNamespace(
                    execution=SimpleNamespace(channel="mcp"),
                    client_id=principal.client_id,
                    oauth_scopes=principal.oauth_scopes,
                )

        resolver = PrincipalResolver()
        authenticator = OAuthMcpContextAuthenticator(
            token_validator=gated_validator,
            principal_resolver=resolver,
            trusted_issuers=frozenset({self.issuer}),
            expected_audience=self.audience,
            allowed_client_ids=frozenset({self.application.client_id}),
        )
        request_context = {
            "business_selector": "integration-test-business",
            "request_id": "mcp-revocation-request",
            "correlation_id": "mcp-revocation-correlation",
            "disclosure_purpose": "restaurant_operations",
        }

        authenticated = authenticator.authenticate(bearer_token=bearer, **request_context)
        self.assertEqual(authenticated.context.client_id, self.application.client_id)
        self.assertEqual(len(resolver.calls), 1)

        # The persisted EatHub registry is the online kill switch for issued JWTs.
        from mcp_oauth_server.models import OAuthClient
        OAuthClient.objects.filter(pk=self.oauth_client.pk).update(
            status=OAuthClient.Status.DISABLED
        )
        self.assertFalse(runtime_dot_checker.is_active(**runtime_check_args))
        with self.assertRaises(AccessTokenValidationError):
            authenticator.authenticate(bearer_token=bearer, **request_context)
        self.assertEqual(len(resolver.calls), 1)

        checksum = hashlib.sha256(bearer.encode("utf-8")).hexdigest()
        stored = AccessToken.objects.get(token_checksum=checksum)
        self.assertEqual(stored.token, "")
        revoke_access_token(stored)
        self.assertFalse(runtime_dot_checker.is_active(**runtime_check_args))

        with self.assertRaises(AccessTokenValidationError):
            authenticator.authenticate(bearer_token=bearer, **request_context)
        self.assertEqual(len(resolver.calls), 1)
        self.assertFalse(AccessToken.objects.filter(token_checksum=checksum).exists())
