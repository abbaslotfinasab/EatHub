"""Real DOT PKCE bearer through HTTPS JWKS and MCP HTTP into tenant/RBAC.

The test-only JWKS origin and MCP server bind to loopback. It exercises live
DOT revocation, cryptographic verification, member resolution, tenant scoping,
and dispatcher authorization without mounting production routes.
"""
from __future__ import annotations

import asyncio
import base64
import hashlib
import importlib.util
import json
import ssl
import tempfile
import secrets
import socket
import threading
import time
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse
from unittest import skipUnless

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography import x509
from cryptography.hazmat.primitives import hashes
from cryptography.x509.oid import NameOID
from jwt import PyJWKClient
from django.contrib.auth import get_user_model
from django.test import TransactionTestCase, override_settings

from accounts.application.tenant_context import TenantContextResolver
from accounts.infrastructure.django.first_party_member_subject_resolver import (
    DjangoFirstPartyMemberSubjectResolver,
)
from accounts.infrastructure.django.membership_read_repository import (
    DjangoMembershipReadRepository,
)
from accounts.models import Business, Membership, Permission, Role, RolePermission
from capabilities.dispatcher import CapabilityDispatcher
from capabilities.policy import CapabilityPolicy
from capabilities.schema_validation import JsonSchema202012Validator
from mcp_oauth_server.signing import build_jwks, load_active_signing_key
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
    OAuthScopePolicy, OAuthScopeRequirement,
)
from mcp_sdk_spike.trusted_context_factory import McpOAuthTrustedContextFactory
from products.capabilities.orders_list import (
    build_restaurant_member_orders_capability_registry,
)
from products.models import Order


ISSUER = "https://auth.eathub.example/o"
AUDIENCE = "https://mcp.eathub.example"
OAUTH_SCOPE = "eathub:mcp:read"
REDIRECT_URI = "https://client.example.test/callback"
DISCLOSURE_PURPOSE = "restaurant_service"
CAPABILITY_ID = "orders.list"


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
    importlib.util.find_spec("oauth2_provider") is not None,
    "OAuth spike dependencies are installed only in the isolated OAuth CI job.",
)
class RealDotMcpLiveJwksTenantRbacTests(TransactionTestCase):
    reset_sequences = True

    def setUp(self):
        from oauth2_provider.models import Application
        from accounts.services.business_service import BusinessService

        self.private_key = rsa.generate_private_key(
            public_exponent=65537, key_size=2048,
        )
        self.private_pem = self.private_key.private_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PrivateFormat.PKCS8,
            encryption_algorithm=serialization.NoEncryption(),
        ).decode("ascii")
        self.signing_key = load_active_signing_key(
            private_key_pem=self.private_pem,
            key_id="real-dot-mcp-tenant-key",
            algorithm="RS256",
        )
        self._start_live_jwks_server()
        self.user = get_user_model().objects.create_user(
            email="real-dot-mcp-tenant@example.test",
            password="test-only-password",
            name="Real DOT MCP Tenant",
            number="mcp-tenant-0001",
        )
        self.allowed_business = BusinessService.create_business(
            self.user, "Real DOT MCP Allowed Restaurant",
        )
        self.allowed_order = Order.objects.create(
            business=self.allowed_business,
            order_type=Order.OrderType.TAKEAWAY,
            status=Order.Status.CONFIRMED,
        )

        # A second, real membership exists but its custom role lacks orders.view.
        self.denied_business = Business.objects.create(
            name="Real DOT MCP Restricted Restaurant",
            slug="real-dot-mcp-restricted",
        )
        limited_role = Role.objects.create(
            business=self.denied_business,
            name="Restricted Operator",
            code="restricted_operator",
            is_system=False,
        )
        orders_view, _ = Permission.objects.get_or_create(
            code="orders.view",
            defaults={
                "name": "View orders",
                "description": "View restaurant orders",
            },
        )
        # Intentionally do not attach orders.view to the role.
        self.assertFalse(
            RolePermission.objects.filter(
                role=limited_role, permission=orders_view,
            ).exists()
        )
        Membership.objects.create(
            user=self.user,
            business=self.denied_business,
            role=limited_role,
            is_active=True,
        )
        self.denied_order = Order.objects.create(
            business=self.denied_business,
            order_type=Order.OrderType.TAKEAWAY,
            status=Order.Status.CONFIRMED,
        )

        self.unowned_business = Business.objects.create(
            name="Real DOT MCP Unowned Restaurant",
            slug="real-dot-mcp-unowned",
        )
        self.application = Application.objects.create(
            name="Real DOT MCP Tenant PKCE client",
            user=self.user,
            client_type=Application.CLIENT_PUBLIC,
            authorization_grant_type=Application.GRANT_AUTHORIZATION_CODE,
            redirect_uris=REDIRECT_URI,
            skip_authorization=True,
        )
        self.settings_override = override_settings(
            MCP_OAUTH_JWT_ISSUER=ISSUER,
            MCP_OAUTH_JWT_RESOURCE_AUDIENCE=AUDIENCE,
            MCP_OAUTH_JWT_KEY_ID="real-dot-mcp-tenant-key",
            MCP_OAUTH_PERSISTED_SIGNING_ENABLED=True,
            MCP_OAUTH_CLIENT_ENABLED={self.application.client_id: True},
            MCP_OAUTH_CLIENT_SCOPE_POLICY={
                self.application.client_id: (OAUTH_SCOPE,),
            },
        )
        self.settings_override.enable()
        from unittest.mock import patch
        from mcp_oauth_server.signing import SigningKey
        self._signing_loader = patch(
            "mcp_oauth_spike.jwt_issuer.load_active_signing_key_from_store",
            return_value=self.signing_key,
        )
        self._signing_loader.start()
        self.client.force_login(self.user)

    def tearDown(self):
        self._stop_live_jwks_server()
        self._signing_loader.stop()
        self.settings_override.disable()
        super().tearDown()

    def _start_live_jwks_server(self):
        self._jwks_temp_dir = tempfile.TemporaryDirectory()
        tls_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        now = datetime.now(timezone.utc)
        subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "localhost")])
        certificate = (
            x509.CertificateBuilder()
            .subject_name(subject).issuer_name(subject)
            .public_key(tls_key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(now - timedelta(minutes=1))
            .not_valid_after(now + timedelta(days=1))
            .add_extension(x509.SubjectAlternativeName([x509.DNSName("localhost")]), critical=False)
            .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
            .sign(tls_key, hashes.SHA256())
        )
        cert_path = f"{self._jwks_temp_dir.name}/cert.pem"
        key_path = f"{self._jwks_temp_dir.name}/key.pem"
        ca_path = f"{self._jwks_temp_dir.name}/ca.pem"
        cert_pem = certificate.public_bytes(serialization.Encoding.PEM)
        key_pem = tls_key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
        for path, data in ((cert_path, cert_pem), (key_path, key_pem), (ca_path, cert_pem)):
            with open(path, "wb") as target:
                target.write(data)

        self.jwks = build_jwks([self.signing_key])
        self.jwks_request_count = 0
        test_case = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                if self.path != "/o/.well-known/jwks.json":
                    self.send_error(404)
                    return
                test_case.jwks_request_count += 1
                body = json.dumps(test_case.jwks, separators=(",", ":")).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/jwk-set+json")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "public, max-age=60")
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, _format, *_args):
                return

        self.jwks_server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        tls_context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        tls_context.minimum_version = ssl.TLSVersion.TLSv1_2
        tls_context.load_cert_chain(cert_path, key_path)
        self.jwks_server.socket = tls_context.wrap_socket(
            self.jwks_server.socket, server_side=True,
        )
        port = self.jwks_server.server_address[1]
        self.jwks_url = f"https://localhost:{port}/o/.well-known/jwks.json"
        self.jwks_ssl_context = ssl.create_default_context(cafile=ca_path)
        self.jwks_thread = threading.Thread(
            target=self.jwks_server.serve_forever, daemon=True,
        )
        self.jwks_thread.start()

    def _stop_live_jwks_server(self):
        server = getattr(self, "jwks_server", None)
        if server is not None:
            server.shutdown()
            server.server_close()
            self.jwks_thread.join(timeout=5)
            self.assertFalse(self.jwks_thread.is_alive())
        temp_dir = getattr(self, "_jwks_temp_dir", None)
        if temp_dir is not None:
            temp_dir.cleanup()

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
                "scope": OAUTH_SCOPE,
                "state": "real-dot-mcp-tenant-state",
                "code_challenge": challenge,
                "code_challenge_method": "S256",
                "resource": AUDIENCE,
            },
        )
        self.assertEqual(
            response.status_code, 302,
            response.content.decode("utf-8", errors="replace"),
        )
        callback = urlparse(response["Location"])
        self.assertEqual(
            f"{callback.scheme}://{callback.netloc}{callback.path}",
            REDIRECT_URI,
        )
        params = parse_qs(callback.query)
        self.assertEqual(params.get("state"), ["real-dot-mcp-tenant-state"])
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
                jwks_url=self.jwks_url,
                allowed_algorithms=frozenset({"RS256"}),
                accepted_token_types=frozenset({"at+jwt"}),
                leeway_seconds=0,
                max_token_lifetime_seconds=900,
                jwks_cache_seconds=300,
                network_timeout_seconds=1,
            ),
            jwks_client=PyJWKClient(
                self.jwks_url,
                cache_keys=True,
                lifespan=300,
                timeout=2,
                ssl_context=self.jwks_ssl_context,
            ),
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

        registry = build_restaurant_member_orders_capability_registry()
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
                    required_scopes=frozenset({OAUTH_SCOPE}),
                ),
            )),
            publication_allowlist={
                CAPABILITY_ID: (CAPABILITY_ID, "1.0.0"),
            },
        )

    def test_real_dot_mcp_uses_live_https_jwks_revocation_and_tenant_rbac(self):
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
        import uvicorn

        server = None
        thread = None

        def run_server():
            from django.db import connections
            try:
                server.run(sockets=[listener])
            finally:
                connections.close_all()

        server = uvicorn.Server(uvicorn.Config(
            app,
            host="127.0.0.1",
            port=port,
            log_level="warning",
            lifespan="on",
        ))
        thread = threading.Thread(
            target=run_server,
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

            async def invoke_for_business(business_id):
                import httpx2
                from mcp import Client
                from mcp.client.streamable_http import streamable_http_client

                async with httpx2.AsyncClient(
                    headers={
                        "Authorization": f"Bearer {bearer}",
                        "X-Business-Id": str(business_id),
                    },
                    timeout=httpx2.Timeout(30.0, read=300.0),
                ) as http_client:
                    transport = streamable_http_client(
                        f"http://127.0.0.1:{port}/mcp",
                        http_client=http_client,
                    )
                    async with Client(transport, mode="auto") as client:
                        listed = await client.list_tools()
                        self.assertEqual(
                            [tool.name for tool in listed.tools],
                            [CAPABILITY_ID],
                        )
                        return await client.call_tool(
                            CAPABILITY_ID,
                            {"limit": 10, "offset": 0},
                        )

            allowed = asyncio.run(invoke_for_business(self.allowed_business.pk))
            self.assertFalse(allowed.is_error)
            self.assertEqual(allowed.structured_content["count"], 1)
            self.assertEqual(
                [item["id"] for item in allowed.structured_content["results"]],
                [self.allowed_order.pk],
            )
            self.assertNotIn(
                self.denied_order.pk,
                [item["id"] for item in allowed.structured_content["results"]],
            )
            self.assertGreaterEqual(
                self.jwks_request_count, 1,
                "The MCP bearer validator must fetch the signing key over live HTTPS.",
            )

            missing_permission = asyncio.run(
                invoke_for_business(self.denied_business.pk)
            )
            self.assertTrue(missing_permission.is_error)
            self.assertEqual(
                missing_permission.structured_content["error"]["code"],
                "PERMISSION_DENIED",
            )

            no_membership = asyncio.run(
                invoke_for_business(self.unowned_business.pk)
            )
            self.assertTrue(no_membership.is_error)
            self.assertEqual(
                no_membership.structured_content["error"]["code"],
                "AUTHENTICATION_REQUIRED",
            )

            # Revocation must be observed online by the same real HTTP/MCP path,
            # even though the JWT remains cryptographically valid and unexpired.
            import hashlib
            from oauth2_provider.models import AccessToken, revoke_access_token

            checksum = hashlib.sha256(bearer.encode("utf-8")).hexdigest()
            stored_token = AccessToken.objects.get(token_checksum=checksum)
            revoke_access_token(stored_token)
            revoked = asyncio.run(invoke_for_business(self.allowed_business.pk))
            self.assertTrue(revoked.is_error)
            self.assertEqual(
                revoked.structured_content["error"]["code"],
                "AUTHENTICATION_REQUIRED",
            )

        finally:
            server.should_exit = True
            thread.join(timeout=10)
            if thread.is_alive():
                server.force_exit = True
                thread.join(timeout=5)
            listener.close()
            self.assertFalse(
                thread.is_alive(),
                "Loopback MCP server did not stop cleanly.",
            )


if __name__ == "__main__":
    import unittest
    unittest.main()
