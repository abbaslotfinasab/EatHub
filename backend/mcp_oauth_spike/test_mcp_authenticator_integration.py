"""Real DOT -> RS256/JWK validation -> online revocation -> MCP identity integration.

Runs only under the isolated OAuth spike settings. The signing key and JWK are
ephemeral test fixtures; the test does not publish an OAuth/JWKS or MCP route.
"""
from __future__ import annotations

import base64
import hashlib
import importlib.util
import secrets
from unittest import skipUnless

import jwt
from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings

from accounts.application.tenant_context import TenantContextResolver
from accounts.infrastructure.django.first_party_member_subject_resolver import (
    DjangoFirstPartyMemberSubjectResolver,
)
from accounts.infrastructure.django.membership_read_repository import (
    DjangoMembershipReadRepository,
)
from mcp_oauth_server.signing import build_jwks, load_active_signing_key
from mcp_sdk_spike.jwks_token_validator import (
    JwksAccessTokenValidator,
    JwksValidationConfig,
)
from mcp_sdk_spike.member_revocation_gate import (
    DotActivityCheckerAdapter,
    MemberRevocationAwareValidator,
)
from mcp_sdk_spike.oauth_context_authenticator import OAuthMcpContextAuthenticator
from mcp_sdk_spike.principal_context import McpPrincipalContextResolver
from mcp_sdk_spike.token_validation_contract import AccessTokenValidationError


ISSUER = "https://auth.eathub.example/o"
AUDIENCE = "https://mcp.eathub.example"
SCOPE = "eathub:mcp:read"
REDIRECT_URI = "https://client.example.test/callback"


class _StaticJwksDocument:
    """Expose a real public JWK through PyJWT's signing-key resolver contract.

    This avoids making CI depend on public DNS/TLS while retaining PyJWT's real
    JWK parsing, kid selection and RS256 signature verification. A live HTTPS
    JWKS endpoint remains a separate transport/publication integration gate.
    """

    def __init__(self, jwks: dict):
        self._keys = {
            item["kid"]: jwt.PyJWK.from_dict(item)
            for item in jwks["keys"]
        }

    def get_signing_key_from_jwt(self, token: str):
        kid = jwt.get_unverified_header(token).get("kid")
        key = self._keys.get(kid)
        if key is None:
            raise jwt.PyJWKClientError("Unknown signing key.")
        return key


class _DjangoActiveUserReader:
    def is_active(self, *, user_id: int) -> bool:
        return get_user_model()._default_manager.filter(
            pk=user_id, is_active=True,
        ).exists()


@skipUnless(
    importlib.util.find_spec("oauth2_provider") is not None,
    "OAuth spike dependencies are installed only in the isolated OAuth CI job.",
)
class RealDotJwksMcpAuthenticatorTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        from oauth2_provider.models import Application
        from cryptography.hazmat.primitives import serialization
        from cryptography.hazmat.primitives.asymmetric import rsa

        private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        cls.private_pem = private_key.private_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PrivateFormat.PKCS8,
            encryption_algorithm=serialization.NoEncryption(),
        ).decode("ascii")
        cls.user = get_user_model().objects.create_user(
            email="real-dot-mcp-auth@example.test",
            password="test-only-password",
            name="Real DOT MCP Auth",
        )
        cls.application = Application.objects.create(
            name="Real DOT MCP Auth PKCE client",
            user=cls.user,
            client_type=Application.CLIENT_PUBLIC,
            authorization_grant_type=Application.GRANT_AUTHORIZATION_CODE,
            redirect_uris=REDIRECT_URI,
            skip_authorization=True,
        )
        cls._signing_settings = override_settings(
            MCP_OAUTH_JWT_ISSUER=ISSUER,
            MCP_OAUTH_JWT_RESOURCE_AUDIENCE=AUDIENCE,
            MCP_OAUTH_JWT_KEY_ID="real-dot-jwks-test-key",
            MCP_OAUTH_PERSISTED_SIGNING_ENABLED=True,
        )
        cls._signing_settings.enable()
        from unittest.mock import patch
        from cryptography.hazmat.primitives import serialization
        from mcp_oauth_server.signing import SigningKey
        private_key = serialization.load_pem_private_key(cls.private_pem.encode("ascii"), password=None)
        cls._signing_loader = patch(
            "mcp_oauth_spike.jwt_issuer.load_active_signing_key_from_store",
            return_value=SigningKey("real-dot-jwks-test-key", private_key),
        )
        cls._signing_loader.start()
        cls._client_settings = override_settings(
            MCP_OAUTH_CLIENT_ENABLED={cls.application.client_id: True},
            MCP_OAUTH_CLIENT_SCOPE_POLICY={
                cls.application.client_id: (SCOPE,),
            },
        )
        cls._client_settings.enable()

    @classmethod
    def tearDownClass(cls):
        cls._client_settings.disable()
        cls._signing_loader.stop()
        cls._signing_settings.disable()
        super().tearDownClass()

    def setUp(self):
        self.client.force_login(self.user)

    @staticmethod
    def _pkce_pair():
        verifier = secrets.token_urlsafe(64)
        digest = hashlib.sha256(verifier.encode("ascii")).digest()
        challenge = base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")
        return verifier, challenge

    def _issue_access_token(self):
        from urllib.parse import parse_qs, urlparse

        verifier, challenge = self._pkce_pair()
        response = self.client.get(
            "/o/authorize/",
            {
                "response_type": "code",
                "client_id": self.application.client_id,
                "redirect_uri": REDIRECT_URI,
                "scope": SCOPE,
                "state": "real-dot-mcp-auth-state",
                "code_challenge": challenge,
                "code_challenge_method": "S256",
                "resource": AUDIENCE,
            },
        )
        self.assertEqual(response.status_code, 302, response.content.decode("utf-8", errors="replace"))
        callback = urlparse(response["Location"])
        self.assertEqual(
            f"{callback.scheme}://{callback.netloc}{callback.path}",
            REDIRECT_URI,
        )
        params = parse_qs(callback.query)
        self.assertEqual(params.get("state"), ["real-dot-mcp-auth-state"])
        code = params["code"][0]

        exchanged = self.client.post(
            "/o/token/",
            {
                "grant_type": "authorization_code",
                "code": code,
                "redirect_uri": REDIRECT_URI,
                "client_id": self.application.client_id,
                "code_verifier": verifier,
                "resource": AUDIENCE,
            },
        )
        self.assertEqual(
            exchanged.status_code, 200,
            exchanged.content.decode("utf-8", errors="replace"),
        )
        return exchanged.json()["access_token"]

    def _build_authenticator(self):
        from mcp_oauth_spike.dot_revocation import DotAccessTokenActivityChecker

        signing_key = load_active_signing_key(
            private_key_pem=self.private_pem,
            key_id="real-dot-jwks-test-key",
            algorithm="RS256",
        )
        jwks = build_jwks([signing_key])
        cryptographic_validator = JwksAccessTokenValidator(
            config=JwksValidationConfig(
                issuer=ISSUER,
                audience=AUDIENCE,
                jwks_url=f"{ISSUER}/.well-known/jwks.json",
                allowed_algorithms=frozenset({"RS256"}),
                accepted_token_types=frozenset({"at+jwt"}),
                leeway_seconds=0,
                max_token_lifetime_seconds=900,
                jwks_cache_seconds=300,
                network_timeout_seconds=1,
            ),
            jwks_client=_StaticJwksDocument(jwks),
        )
        revocation_aware_validator = MemberRevocationAwareValidator(
            delegate=cryptographic_validator,
            member_issuer=ISSUER,
            activity_checker=DotActivityCheckerAdapter(
                checker=DotAccessTokenActivityChecker(),
            ),
        )
        principal_resolver = McpPrincipalContextResolver(
            expected_issuer=ISSUER,
            expected_audience=AUDIENCE,
            identity_users=DjangoFirstPartyMemberSubjectResolver(
                trusted_issuer=ISSUER,
            ),
            users=_DjangoActiveUserReader(),
            tenants=TenantContextResolver(DjangoMembershipReadRepository()),
        )
        return OAuthMcpContextAuthenticator(
            token_validator=revocation_aware_validator,
            principal_resolver=principal_resolver,
            expected_issuer=ISSUER,
            expected_audience=AUDIENCE,
            allowed_client_ids=frozenset({self.application.client_id}),
        )

    def test_real_pkce_token_is_verified_resolved_and_blocked_after_dot_revocation(self):
        from oauth2_provider.models import AccessToken, revoke_access_token

        bearer = self._issue_access_token()
        header = jwt.get_unverified_header(bearer)
        self.assertEqual(header["alg"], "RS256")
        self.assertEqual(header["typ"], "at+jwt")
        self.assertEqual(header["kid"], "real-dot-jwks-test-key")

        authenticator = self._build_authenticator()
        invocation = authenticator.authenticate(
            bearer_token=bearer,
            business_selector=None,
            request_id="real-dot-mcp-auth-request",
            correlation_id="real-dot-mcp-auth-correlation",
            disclosure_purpose="restaurant_account_management",
        )
        self.assertEqual(invocation.execution.actor.actor_id, str(self.user.pk))
        self.assertEqual(invocation.execution.tenant.business_id, None)
        self.assertEqual(invocation.oauth_scopes, frozenset({SCOPE}))

        checksum = hashlib.sha256(bearer.encode("utf-8")).hexdigest()
        stored = AccessToken.objects.get(token_checksum=checksum)
        self.assertEqual(stored.token, "")
        revoke_access_token(stored)

        with self.assertRaises(AccessTokenValidationError):
            authenticator.authenticate(
                bearer_token=bearer,
                business_selector=None,
                request_id="revoked-dot-request",
                correlation_id="revoked-dot-correlation",
                disclosure_purpose="restaurant_account_management",
            )

    def test_tampered_signature_is_rejected_before_principal_resolution(self):
        bearer = self._issue_access_token()
        authenticator = self._build_authenticator()
        header, payload, signature = bearer.split(".")
        replacement = ("A" if signature[0] != "A" else "B") + signature[1:]
        tampered = ".".join((header, payload, replacement))
        with self.assertRaises(AccessTokenValidationError):
            authenticator.authenticate(
                bearer_token=tampered,
                business_selector=None,
                request_id="tampered-request",
                correlation_id="tampered-correlation",
                disclosure_purpose="restaurant_account_management",
            )

    def test_inactive_local_user_is_not_resolved_from_a_valid_signed_subject(self):
        bearer = self._issue_access_token()
        authenticator = self._build_authenticator()
        self.user.is_active = False
        self.user.save(update_fields=["is_active"])
        with self.assertRaises(PermissionError):
            authenticator.authenticate(
                bearer_token=bearer,
                business_selector=None,
                request_id="inactive-user-request",
                correlation_id="inactive-user-correlation",
                disclosure_purpose="restaurant_account_management",
            )
