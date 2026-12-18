"""PostgreSQL concurrency coverage for refresh-vs-disable serialization.

Runs only under the isolated OAuth settings and uses TransactionTestCase so
worker threads receive independent database connections and real row locks.
"""
import base64
import hashlib
import importlib.util
import os
import secrets
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.db import close_old_connections, connection
from django.test import TransactionTestCase, override_settings
from unittest import skipUnless


@skipUnless(
    importlib.util.find_spec("oauthlib") is not None
    and os.environ.get("DJANGO_SETTINGS_MODULE") == "EatHub.settings_mcp_oauth_spike"
    and "oauth2_provider" in settings.INSTALLED_APPS
    and connection.vendor == "postgresql",
    "OAuth concurrency tests require isolated OAuth settings and PostgreSQL row locks.",
)
class RefreshDisablePostgreSQLRaceTests(TransactionTestCase):
    reset_sequences = True

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        from cryptography.hazmat.primitives import serialization
        from cryptography.hazmat.primitives.asymmetric import rsa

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
        cls._settings_override = override_settings(
            MCP_OAUTH_JWT_ISSUER="https://auth.eathub.example/o",
            MCP_OAUTH_JWT_RESOURCE_AUDIENCE="https://mcp.eathub.example",
            MCP_OAUTH_JWT_PRIVATE_KEY=cls.private_pem,
            MCP_OAUTH_JWT_KEY_ID="registry-race-test-key",
            MCP_OAUTH_JWT_ALGORITHM="RS256",
            # Concurrency fixture isolates client-disable behavior from managed-key lifecycle.
            MCP_OAUTH_ALLOW_LEGACY_STATIC_SIGNING_KEY=True,
            MCP_OAUTH_CLIENT_ENABLED={},
            MCP_OAUTH_CLIENT_SCOPE_POLICY={},
        )
        cls._settings_override.enable()

    @classmethod
    def tearDownClass(cls):
        cls._settings_override.disable()
        super().tearDownClass()

    def setUp(self):
        from mcp_oauth_server.client_lifecycle import activate_client, provision_public_client
        from mcp_oauth_server.models import OAuthClient
        from oauth2_provider.models import Application

        user_model = get_user_model()
        suffix = secrets.token_hex(4)
        self.operator = user_model.objects.create_user(
            email=f"race-operator-{suffix}@example.test",
            password="test-password",
            name="Race Test Operator",
            number=f"rop-{suffix}",
        )
        self.operator.is_staff = True
        self.operator.save(update_fields=["is_staff"])
        self.operator.user_permissions.add(
            Permission.objects.get(content_type__app_label="mcp_oauth_server", codename="manage_oauth_clients")
        )
        self.member = user_model.objects.create_user(
            email=f"race-member-{suffix}@example.test",
            password="test-password",
            name="Race Test Member",
            number=f"rme-{suffix}",
        )
        self.redirect_uri = "https://race-client.example.test/callback"
        pending = provision_public_client(
            actor=self.operator,
            owner=self.member,
            display_name="Refresh disable race test",
            environment=OAuthClient.Environment.DEVELOPMENT,
            redirect_uris=[self.redirect_uri],
            resource_audiences=["https://mcp.eathub.example"],
            allowed_scopes=["eathub:mcp:read"],
        )
        self.oauth_client = activate_client(
            actor=self.operator, client_id=pending.client_id
        )
        self.application = Application.objects.get(
            pk=self.oauth_client.dot_application_id
        )
        self.member_http = self._authorized_client()

    def _authorized_client(self):
        from django.test import Client

        client = Client()
        client.force_login(self.member)
        return client

    @staticmethod
    def _pkce_pair():
        verifier = secrets.token_urlsafe(64)
        digest = hashlib.sha256(verifier.encode("ascii")).digest()
        challenge = base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")
        return verifier, challenge

    def _issue_refresh_token(self):
        from urllib.parse import parse_qs, urlparse

        verifier, challenge = self._pkce_pair()
        params = {
            "response_type": "code",
            "client_id": self.oauth_client.client_id,
            "redirect_uri": self.redirect_uri,
            "scope": "eathub:mcp:read",
            "state": "race-state",
            "code_challenge": challenge,
            "code_challenge_method": "S256",
            "resource": "https://mcp.eathub.example",
        }
        consent = self.member_http.get("/o/authorize/", params)
        self.assertEqual(consent.status_code, 200)
        approved = self.member_http.post(
            "/o/authorize/", {**params, "allow": "Authorize"}
        )
        self.assertEqual(approved.status_code, 302)
        code = parse_qs(urlparse(approved["Location"]).query)["code"][0]
        exchanged = self.member_http.post(
            "/o/token/",
            {
                "grant_type": "authorization_code",
                "code": code,
                "redirect_uri": self.redirect_uri,
                "client_id": self.oauth_client.client_id,
                "code_verifier": verifier,
                "resource": "https://mcp.eathub.example",
            },
        )
        self.assertEqual(
            exchanged.status_code, 200,
            exchanged.content.decode("utf-8", errors="replace"),
        )
        return exchanged.json()["refresh_token"]

    def test_refresh_racing_disable_never_leaves_credentials_for_disabled_client(self):
        from mcp_oauth_server.client_lifecycle import disable_client
        from mcp_oauth_server.models import OAuthClient
        from oauth2_provider.models import AccessToken, RefreshToken

        refresh_token = self._issue_refresh_token()
        barrier = Barrier(3)

        def refresh_worker():
            close_old_connections()
            try:
                http = self._authorized_client()
                barrier.wait(timeout=10)
                response = http.post(
                    "/o/token/",
                    {
                        "grant_type": "refresh_token",
                        "refresh_token": refresh_token,
                        "client_id": self.oauth_client.client_id,
                        "resource": "https://mcp.eathub.example",
                    },
                )
                return response.status_code
            finally:
                close_old_connections()

        def disable_worker():
            close_old_connections()
            try:
                barrier.wait(timeout=10)
                disable_client(
                    actor=self.operator,
                    client_id=self.oauth_client.client_id,
                    reason="Concurrent refresh/disable race test",
                )
                return "disabled"
            finally:
                close_old_connections()

        with ThreadPoolExecutor(max_workers=2) as pool:
            refresh_future = pool.submit(refresh_worker)
            disable_future = pool.submit(disable_worker)
            barrier.wait(timeout=10)
            refresh_status = refresh_future.result(timeout=30)
            disable_result = disable_future.result(timeout=30)

        self.assertIn(refresh_status, {200, 400})
        self.assertEqual(disable_result, "disabled")
        self.oauth_client.refresh_from_db()
        self.assertEqual(self.oauth_client.status, OAuthClient.Status.DISABLED)
        self.assertFalse(
            RefreshToken.objects.filter(application=self.application).exists()
        )
        self.assertFalse(
            AccessToken.objects.filter(application=self.application).exists()
        )
