"""End-to-end DOT → signed JWT → MCP issuer router → online revocation test."""
import base64
import hashlib
import importlib.util
import secrets
from types import SimpleNamespace
from urllib.parse import parse_qs, urlparse
from unittest import skipUnless

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings


@skipUnless(
    importlib.util.find_spec("oauthlib") is not None,
    "OAuth spike dependencies are installed only in the isolated OAuth CI job",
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
            skip_authorization=True,
        )

    def setUp(self):
        self.client.force_login(self.user)
        self._signing_settings = override_settings(
            MCP_OAUTH_JWT_ISSUER=self.issuer,
            MCP_OAUTH_JWT_PRIVATE_KEY=self.private_pem,
            MCP_OAUTH_JWT_KEY_ID="mcp-revocation-integration-key",
            MCP_OAUTH_JWT_ALGORITHM="RS256",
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
        authorization = self.client.get("/o/authorize/", params)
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

        from mcp_oauth_spike.dot_revocation import DotAccessTokenActivityChecker
        from mcp_sdk_spike.issuer_routing_validator import IssuerRoutingAccessTokenValidator
        from mcp_sdk_spike.jwks_token_validator import JwksAccessTokenValidator, JwksValidationConfig
        from mcp_sdk_spike.member_revocation_gate import (
            DotActivityCheckerAdapter,
            MemberRevocationAwareValidator,
        )
        from mcp_sdk_spike.oauth_context_authenticator import OAuthMcpContextAuthenticator
        from mcp_sdk_spike.token_validation_contract import AccessTokenValidationError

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
        router = IssuerRoutingAccessTokenValidator(
            validators_by_issuer={self.issuer: crypto_validator},
        )
        dot_checker = DotAccessTokenActivityChecker()
        gated_validator = MemberRevocationAwareValidator(
            delegate=router,
            member_issuer=self.issuer,
            activity_checker=DotActivityCheckerAdapter(checker=dot_checker),
        )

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

        checksum = hashlib.sha256(bearer.encode("utf-8")).hexdigest()
        stored = AccessToken.objects.get(token_checksum=checksum)
        self.assertEqual(stored.token, "")
        revoke_access_token(stored)
        self.assertFalse(runtime_dot_checker.is_active(**runtime_check_args))

        with self.assertRaises(AccessTokenValidationError):
            authenticator.authenticate(bearer_token=bearer, **request_context)
        self.assertEqual(len(resolver.calls), 1)
        self.assertFalse(AccessToken.objects.filter(token_checksum=checksum).exists())
