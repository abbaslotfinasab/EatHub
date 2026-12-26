"""Real DOT bearer through MCP Streamable HTTP into CapabilityDispatcher.

Isolated OAuth-only integration test. The app binds loopback and is assembled
inside the test; no public JWKS/MCP route or production ASGI wiring is added.
"""
from __future__ import annotations

import base64
import hashlib
import secrets
import socket
import threading
import time
import unittest
from urllib.parse import parse_qs, urlparse
from unittest import skipUnless

import jwt
from cryptography.hazmat.primitives.asymmetric import rsa
from django.contrib.auth import get_user_model
from django.test import TransactionTestCase, override_settings
from asgiref.sync import sync_to_async

from accounts.application.tenant_context import TenantContextResolver
from accounts.infrastructure.django.first_party_member_subject_resolver import (
    DjangoFirstPartyMemberSubjectResolver,
)
from accounts.infrastructure.django.membership_read_repository import (
    DjangoMembershipReadRepository,
)
from capabilities.dispatcher import CapabilityDispatcher
from capabilities.policy import CapabilityPolicy
from capabilities.registry import CapabilityDefinition, CapabilityRegistry
from capabilities.schema_validation import JsonSchema202012Validator
from capabilities.types import (
    ActorType, Availability, Effect, Risk, TenantMode,
)
from mcp_oauth_spike.jwt_issuer import published_member_jwks
from mcp_sdk_spike.capability_adapter import McpCapabilityAdapter
from mcp_sdk_spike.jwks_token_validator import (
    JwksAccessTokenValidator, JwksValidationConfig,
)
from mcp_sdk_spike.member_revocation_gate import (
    DotActivityCheckerAdapter, MemberRevocationAwareValidator,
)
from mcp_sdk_spike.oauth_context_authenticator import OAuthMcpContextAuthenticator
from mcp_sdk_spike.principal_context import McpPrincipalContextResolver
from mcp_sdk_spike.token_validation_contract import (
    AccessTokenValidationError, OAuthScopePolicy, OAuthScopeRequirement,
)
from mcp_sdk_spike.trusted_context_factory import McpOAuthTrustedContextFactory


ISSUER = "https://auth.eathub.example/o"
AUDIENCE = "https://mcp.eathub.example"
SCOPE = "eathub:mcp:read"
REDIRECT_URI = "https://client.example.test/callback"
DISCLOSURE_PURPOSE = "restaurant_account_management"
CAPABILITY_ID = "test.identity_probe"


class _StaticJwksDocument:
    """Real PyJWT JWK parsing/signature validation without external DNS."""

    def __init__(self, jwks):
        self._keys = {
            item["kid"]: jwt.PyJWK.from_dict(item)
            for item in jwks["keys"]
        }

    def get_signing_key_from_jwt(self, token):
        kid = jwt.get_unverified_header(token).get("kid")
        key = self._keys.get(kid)
        if key is None:
            raise jwt.PyJWKClientError("Unknown signing key.")
        return key


class _ActiveUserReader:
    def is_active(self, *, user_id: int) -> bool:
        return get_user_model()._default_manager.filter(
            pk=user_id, is_active=True,
        ).exists()


class _AuditSink:
    def record(self, _event):
        return None


class _RateLimiter:
    def check(self, *, rate_limit_class, context):
        return None


@skipUnless(
    __import__("importlib").util.find_spec("oauth2_provider") is not None,
    "OAuth spike dependencies are installed only in the isolated OAuth CI job.",
)
class RealDotMcpStreamableHttpTests(TransactionTestCase):
    reset_sequences = True

    def setUp(self):
        from oauth2_provider.models import Application

        self.private_key = rsa.generate_private_key(
            public_exponent=65537, key_size=2048,
        )
        self.user = get_user_model().objects.create_user(
            email="real-dot-mcp-http@example.test",
            password="test-only-password",
            name="Real DOT MCP HTTP",
        )
        self.application = Application.objects.create(
            name="Real DOT MCP HTTP PKCE client",
            user=self.user,
            client_type=Application.CLIENT_PUBLIC,
            authorization_grant_type=Application.GRANT_AUTHORIZATION_CODE,
            redirect_uris=REDIRECT_URI,
            skip_authorization=True,
        )
        self.settings_override = override_settings(
            MCP_OAUTH_JWT_ISSUER=ISSUER,
            MCP_OAUTH_JWT_RESOURCE_AUDIENCE=AUDIENCE,
            MCP_OAUTH_JWT_KEY_ID="real-dot-mcp-http-key",
            MCP_OAUTH_PERSISTED_SIGNING_ENABLED=True,
            MCP_OAUTH_CLIENT_ENABLED={self.application.client_id: True},
            MCP_OAUTH_CLIENT_SCOPE_POLICY={self.application.client_id: (SCOPE,)},
            MCP_SIGNING_KEYS_ROOT_KEY=base64.b64encode(
                b"mcp-streamable-http-db-root-key!!"
            ).decode("ascii"),
            MCP_SIGNING_KEYS_ROOT_KEYRING_JSON="",
            MCP_SIGNING_KEYS_ACTIVE_ROOT_KEY_VERSION="",
        )
        self.settings_override.enable()

        # Exercise the canonical PostgreSQL key lifecycle instead of mocking
        # the issuer's storage adapter. Token issuance and JWKS verification
        # must both consume the encrypted persisted key through the service.
        from django.contrib.auth.models import Permission
        from mcp_signing_keys.services import stage_signing_key, activate_signing_key

        permission = Permission.objects.get(
            codename="manage_signing_keys",
            content_type__app_label="mcp_signing_keys",
        )
        self.user.user_permissions.add(permission)
        numbers = self.private_key.public_key().public_numbers()
        encode = lambda value: base64.urlsafe_b64encode(
            value.to_bytes((value.bit_length() + 7) // 8, "big")
        ).rstrip(b"=").decode("ascii")
        public_jwk = {
            "kty": "RSA",
            "use": "sig",
            "alg": "RS256",
            "kid": "real-dot-mcp-http-key",
            "n": encode(numbers.n),
            "e": encode(numbers.e),
        }
        private_pem = self.private_key.private_bytes(
            encoding=__import__("cryptography.hazmat.primitives.serialization", fromlist=["Encoding"]).Encoding.PEM,
            format=__import__("cryptography.hazmat.primitives.serialization", fromlist=["PrivateFormat"]).PrivateFormat.PKCS8,
            encryption_algorithm=__import__("cryptography.hazmat.primitives.serialization", fromlist=["NoEncryption"]).NoEncryption(),
        )
        stage_signing_key(
            actor=self.user,
            key_id="real-dot-mcp-http-key",
            public_jwk=public_jwk,
            private_key_pem=private_pem,
        )
        activate_signing_key(actor=self.user, key_id="real-dot-mcp-http-key")
        self.client.force_login(self.user)

    def tearDown(self):
        self.settings_override.disable()
        super().tearDown()

    @staticmethod
    def _pkce_pair():
        verifier = secrets.token_urlsafe(64)
        digest = hashlib.sha256(verifier.encode("ascii")).digest()
        challenge = base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")
        return verifier, challenge

    def _issue_access_token(self):
        verifier, challenge = self._pkce_pair()
        response = self.client.get(
            "/o/authorize/",
            {
                "response_type": "code",
                "client_id": self.application.client_id,
                "redirect_uri": REDIRECT_URI,
                "scope": SCOPE,
                "state": "real-dot-mcp-http-state",
                "code_challenge": challenge,
                "code_challenge_method": "S256",
                "resource": AUDIENCE,
            },
        )
        self.assertEqual(response.status_code, 302, response.content.decode("utf-8", errors="replace"))
        callback = urlparse(response["Location"])
        self.assertEqual(
            f"{callback.scheme}://{callback.netloc}{callback.path}", REDIRECT_URI,
        )
        params = parse_qs(callback.query)
        self.assertEqual(params.get("state"), ["real-dot-mcp-http-state"])
        exchanged = self.client.post(
            "/o/token/",
            {
                "grant_type": "authorization_code",
                "code": params["code"][0],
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

    def _build_adapter(self):
        from mcp_oauth_spike.dot_revocation import DotAccessTokenActivityChecker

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
            jwks_client=_StaticJwksDocument(published_member_jwks()),
        )
        validator = MemberRevocationAwareValidator(
            delegate=cryptographic_validator,
            member_issuer=ISSUER,
            activity_checker=DotActivityCheckerAdapter(
                checker=DotAccessTokenActivityChecker(),
            ),
        )
        authenticator = OAuthMcpContextAuthenticator(
            token_validator=validator,
            principal_resolver=McpPrincipalContextResolver(
                expected_issuer=ISSUER,
                expected_audience=AUDIENCE,
                identity_users=DjangoFirstPartyMemberSubjectResolver(
                    trusted_issuer=ISSUER,
                ),
                users=_ActiveUserReader(),
                tenants=TenantContextResolver(DjangoMembershipReadRepository()),
            ),
            expected_issuer=ISSUER,
            expected_audience=AUDIENCE,
            allowed_client_ids=frozenset({self.application.client_id}),
        )
        context_factory = McpOAuthTrustedContextFactory(
            authenticator=authenticator,
            disclosure_purpose=DISCLOSURE_PURPOSE,
        )

        registry = CapabilityRegistry()
        definition = CapabilityDefinition(
            capability_id=CAPABILITY_ID,
            version="1.0.0",
            summary="Read authenticated member identity",
            description="Test-only read capability proving trusted context reaches the canonical dispatcher.",
            input_schema={
                "type": "object",
                "properties": {},
                "additionalProperties": False,
            },
            output_schema={
                "type": "object",
                "properties": {
                    "actor_id": {"type": "string"},
                    "channel": {"type": "string"},
                },
                "required": ["actor_id", "channel"],
                "additionalProperties": False,
            },
            handler=lambda _payload, context: {
                "actor_id": context.actor.actor_id,
                "channel": context.channel,
            },
            allowed_actor_types=frozenset({ActorType.RESTAURANT_MEMBER}),
            tenant_mode=TenantMode.PUBLIC,
            effect=Effect.READ,
            risk=Risk.LOW,
            required_scopes=frozenset(),
            allowed_disclosure_purposes=frozenset({DISCLOSURE_PURPOSE}),
            availability=Availability.IMPLEMENTED,
        )
        registry.register(definition)
        dispatcher = CapabilityDispatcher(
            registry=registry,
            validator=JsonSchema202012Validator(),
            policy=CapabilityPolicy(),
            audit_sink=_AuditSink(),
            rate_limiter=_RateLimiter(),
        )
        return McpCapabilityAdapter(
            registry=registry,
            dispatcher=dispatcher,
            context_factory=context_factory,
            schema_validator=JsonSchema202012Validator(),
            oauth_scope_policy=OAuthScopePolicy((
                OAuthScopeRequirement(
                    capability_id=CAPABILITY_ID,
                    required_scopes=frozenset({SCOPE}),
                ),
            )),
            publication_allowlist={
                CAPABILITY_ID: (CAPABILITY_ID, "1.0.0"),
            },
        )

    def test_real_dot_bearer_crosses_loopback_mcp_http_and_dispatcher_then_revocation_denies(self):
        from oauth2_provider.models import AccessToken, revoke_access_token
        import uvicorn
        import httpx2
        from mcp import Client
        from mcp.client.streamable_http import streamable_http_client

        bearer = self._issue_access_token()
        adapter = self._build_adapter()
        app = adapter.build_server().streamable_http_app(
            streamable_http_path="/mcp",
        )
        listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        listener.bind(("127.0.0.1", 0))
        listener.listen(128)
        port = listener.getsockname()[1]
        server = uvicorn.Server(uvicorn.Config(
            app,
            host="127.0.0.1",
            port=port,
            log_level="warning",
            lifespan="on",
        ))
        thread = threading.Thread(
            target=server.run,
            kwargs={"sockets": [listener]},
            daemon=True,
        )
        thread.start()
        try:
            deadline = time.monotonic() + 15
            while time.monotonic() < deadline and not server.started:
                if not thread.is_alive():
                    self.fail("Loopback MCP ASGI server exited before startup.")
                time.sleep(0.05)
            self.assertTrue(server.started, "Loopback MCP ASGI server did not start.")

            async def exercise():
                async with httpx2.AsyncClient(
                    headers={"Authorization": f"Bearer {bearer}"},
                    timeout=httpx2.Timeout(30.0, read=300.0),
                ) as http_client:
                    transport = streamable_http_client(
                        f"http://127.0.0.1:{port}/mcp",
                        http_client=http_client,
                    )
                    async with Client(transport, mode="auto") as client:
                        listed = await client.list_tools()
                        self.assertEqual([tool.name for tool in listed.tools], [CAPABILITY_ID])
                        result = await client.call_tool(CAPABILITY_ID, {})
                        self.assertFalse(result.is_error)
                        self.assertEqual(
                            result.structured_content,
                            {"actor_id": str(self.user.pk), "channel": "mcp"},
                        )

                        def revoke_issued_token():
                            checksum = hashlib.sha256(bearer.encode("utf-8")).hexdigest()
                            stored = AccessToken.objects.get(token_checksum=checksum)
                            if stored.token != "":
                                raise AssertionError("DOT bearer must be checksum-only at rest.")
                            revoke_access_token(stored)

                        await sync_to_async(
                            revoke_issued_token, thread_sensitive=True,
                        )()

                        denied = await client.call_tool(CAPABILITY_ID, {})
                        self.assertTrue(denied.is_error)
                        self.assertEqual(
                            denied.structured_content["error"]["code"],
                            "AUTHENTICATION_REQUIRED",
                        )

            import asyncio
            asyncio.run(exercise())
        finally:
            server.should_exit = True
            thread.join(timeout=10)
            if thread.is_alive():
                server.force_exit = True
                thread.join(timeout=5)
            listener.close()
            self.assertFalse(thread.is_alive(), "Loopback MCP server did not stop cleanly.")


if __name__ == "__main__":
    unittest.main()
