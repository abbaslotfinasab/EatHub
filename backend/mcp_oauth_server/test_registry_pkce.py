"""End-to-end Authorization Code + PKCE coverage using the EatHub client registry.

These tests run only under the isolated OAuth settings. They deliberately avoid
legacy settings-dictionary client policy: the persisted OAuthClient row is the
source of truth for scope, resource, and activation policy.
"""

import importlib.util
import os
from unittest import skipUnless

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.test import TestCase, override_settings


@skipUnless(
    importlib.util.find_spec("oauthlib") is not None
    and os.environ.get("DJANGO_SETTINGS_MODULE") == "EatHub.settings_mcp_oauth_spike"
    and "oauth2_provider" in settings.INSTALLED_APPS,
    "Registry-backed OAuth flow tests require isolated OAuth settings.",
)
class RegistryBackedAuthorizationCodePKCETests(TestCase):
    @classmethod
    def setUpTestData(cls):
        from cryptography.hazmat.primitives import serialization
        from cryptography.hazmat.primitives.asymmetric import rsa
        from mcp_oauth_server.client_lifecycle import activate_client, provision_public_client
        from mcp_oauth_server.models import OAuthClient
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

        user_model = get_user_model()
        cls.operator = user_model.objects.create_user(
            email="registry-oauth-operator@example.test",
            password="test-password",
            name="Registry OAuth Operator",
            number="oauth-op-2001",
        )
        cls.operator.is_staff = True
        cls.operator.save(update_fields=["is_staff"])
        cls.operator.user_permissions.add(
            Permission.objects.get(content_type__app_label="mcp_oauth_server", codename="manage_oauth_clients")
        )
        cls.member = user_model.objects.create_user(
            email="registry-oauth-member@example.test",
            password="test-password",
            name="Registry OAuth Member",
            number="oauth-mem-2002",
        )
        cls.redirect_uri = "https://registry-client.example.test/callback"
        client = provision_public_client(
            actor=cls.operator,
            owner=cls.member,
            display_name="Registry-backed PKCE integration client",
            environment=OAuthClient.Environment.DEVELOPMENT,
            redirect_uris=[cls.redirect_uri],
            resource_audiences=["https://mcp.eathub.example"],
            allowed_scopes=["eathub:mcp:read", "business:create", "employees:role:update", "employees:deactivate"],
        )
        cls.oauth_client = activate_client(
            actor=cls.operator,
            client_id=client.client_id,
        )
        cls.application = Application.objects.get(pk=cls.oauth_client.dot_application_id)

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls._signing_settings = override_settings(
            MCP_OAUTH_JWT_ISSUER="https://auth.eathub.example/o",
            MCP_OAUTH_JWT_RESOURCE_AUDIENCE="https://mcp.eathub.example",
            MCP_OAUTH_JWT_PRIVATE_KEY=cls.private_pem,
            MCP_OAUTH_JWT_KEY_ID="registry-integration-key",
            MCP_OAUTH_JWT_ALGORITHM="RS256",
            # A stale/negative compatibility setting must not override a
            # registered EatHub client; the persisted registry is authoritative.
            MCP_OAUTH_CLIENT_ENABLED={cls.oauth_client.client_id: False},
            MCP_OAUTH_CLIENT_SCOPE_POLICY={},
        )
        cls._signing_settings.enable()

    @classmethod
    def tearDownClass(cls):
        cls._signing_settings.disable()
        super().tearDownClass()

    def setUp(self):
        self.client.force_login(self.member)

    @staticmethod
    def _pkce_pair():
        import base64
        import hashlib
        import secrets

        verifier = secrets.token_urlsafe(64)
        digest = hashlib.sha256(verifier.encode("ascii")).digest()
        challenge = base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")
        return verifier, challenge

    def _authorize_and_exchange(self, *, scope="eathub:mcp:read"):
        from urllib.parse import parse_qs, urlparse

        verifier, challenge = self._pkce_pair()
        params = {
            "response_type": "code",
            "client_id": self.oauth_client.client_id,
            "redirect_uri": self.redirect_uri,
            "scope": scope,
            "state": "registry-backed-state",
            "code_challenge": challenge,
            "code_challenge_method": "S256",
            "resource": "https://mcp.eathub.example",
        }
        consent = self.client.get("/o/authorize/", params)
        self.assertEqual(consent.status_code, 200)
        self.assertTemplateUsed(consent, "oauth2_provider/authorize.html")

        approved = self.client.post("/o/authorize/", {**params, "allow": "Authorize"})
        self.assertEqual(approved.status_code, 302, approved.content.decode("utf-8", errors="replace"))
        callback = urlparse(approved["Location"])
        self.assertEqual(
            f"{callback.scheme}://{callback.netloc}{callback.path}",
            self.redirect_uri,
        )
        values = parse_qs(callback.query)
        self.assertEqual(values.get("state"), ["registry-backed-state"])
        self.assertIn("code", values)

        exchanged = self.client.post(
            "/o/token/",
            {
                "grant_type": "authorization_code",
                "code": values["code"][0],
                "redirect_uri": self.redirect_uri,
                "client_id": self.oauth_client.client_id,
                "code_verifier": verifier,
                "resource": "https://mcp.eathub.example",
            },
        )
        self.assertEqual(exchanged.status_code, 200, exchanged.content.decode("utf-8", errors="replace"))
        return exchanged.json()

    def test_registry_policy_controls_pkce_exchange_and_refresh_rotation(self):
        import jwt
        from oauth2_provider.models import AccessToken, RefreshToken

        payload = self._authorize_and_exchange()
        self.assertTrue(payload.get("access_token"))
        self.assertTrue(payload.get("refresh_token"))

        claims = jwt.decode(
            payload["access_token"],
            self.public_pem,
            algorithms=["RS256"],
            audience="https://mcp.eathub.example",
            issuer="https://auth.eathub.example/o",
        )
        self.assertEqual(claims["client_id"], self.oauth_client.client_id)
        self.assertEqual(claims["sub"], str(self.member.pk))
        self.assertEqual(claims["scope"], "eathub:mcp:read")

        first_refresh = payload["refresh_token"]
        first_row = RefreshToken.objects.get(
            application=self.application,
            user=self.member,
            revoked__isnull=True,
        )
        self.assertTrue(AccessToken.objects.filter(application=self.application).exists())

        rotated = self.client.post(
            "/o/token/",
            {
                "grant_type": "refresh_token",
                "refresh_token": first_refresh,
                "client_id": self.oauth_client.client_id,
                "resource": "https://mcp.eathub.example",
            },
        )
        self.assertEqual(rotated.status_code, 200, rotated.content.decode("utf-8", errors="replace"))
        self.assertNotEqual(rotated.json()["refresh_token"], first_refresh)
        self.assertIsNotNone(
            RefreshToken.objects.get(pk=first_row.pk).revoked
        )
        rotated_claims = jwt.decode(
            rotated.json()["access_token"],
            self.public_pem,
            algorithms=["RS256"],
            audience="https://mcp.eathub.example",
            issuer="https://auth.eathub.example/o",
        )
        self.assertEqual(rotated_claims["client_id"], self.oauth_client.client_id)

    def test_registry_can_issue_and_refresh_granular_business_create_scope(self):
        import jwt

        verifier, challenge = self._pkce_pair()
        params = {
            "response_type": "code",
            "client_id": self.oauth_client.client_id,
            "redirect_uri": self.redirect_uri,
            "scope": "business:create",
            "state": "business-create-state",
            "code_challenge": challenge,
            "code_challenge_method": "S256",
            "resource": "https://mcp.eathub.example",
        }
        consent = self.client.get("/o/authorize/", params)
        self.assertEqual(consent.status_code, 200)
        approved = self.client.post("/o/authorize/", {**params, "allow": "Authorize"})
        self.assertEqual(approved.status_code, 302, approved.content.decode("utf-8", errors="replace"))
        from urllib.parse import parse_qs, urlparse
        code = parse_qs(urlparse(approved["Location"]).query)["code"][0]
        exchanged = self.client.post(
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
        self.assertEqual(exchanged.status_code, 200, exchanged.content.decode("utf-8", errors="replace"))
        payload = exchanged.json()
        claims = jwt.decode(
            payload["access_token"], self.public_pem, algorithms=["RS256"],
            audience="https://mcp.eathub.example",
            issuer="https://auth.eathub.example/o",
        )
        self.assertEqual(claims["scope"], "business:create")

        rotated = self.client.post(
            "/o/token/",
            {
                "grant_type": "refresh_token",
                "refresh_token": payload["refresh_token"],
                "client_id": self.oauth_client.client_id,
                "resource": "https://mcp.eathub.example",
            },
        )
        self.assertEqual(rotated.status_code, 200, rotated.content.decode("utf-8", errors="replace"))
        rotated_claims = jwt.decode(
            rotated.json()["access_token"], self.public_pem, algorithms=["RS256"],
            audience="https://mcp.eathub.example",
            issuer="https://auth.eathub.example/o",
        )
        self.assertEqual(rotated_claims["scope"], "business:create")

    def test_registry_can_issue_and_refresh_employee_role_update_scope(self):
        import jwt

        verifier, challenge = self._pkce_pair()
        params = {
            "response_type": "code",
            "client_id": self.oauth_client.client_id,
            "redirect_uri": self.redirect_uri,
            "scope": "employees:role:update",
            "state": "employee-role-update-state",
            "code_challenge": challenge,
            "code_challenge_method": "S256",
            "resource": "https://mcp.eathub.example",
        }
        consent = self.client.get("/o/authorize/", params)
        self.assertEqual(consent.status_code, 200)
        approved = self.client.post("/o/authorize/", {**params, "allow": "Authorize"})
        self.assertEqual(approved.status_code, 302, approved.content.decode("utf-8", errors="replace"))
        from urllib.parse import parse_qs, urlparse
        code = parse_qs(urlparse(approved["Location"]).query)["code"][0]
        exchanged = self.client.post(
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
        self.assertEqual(exchanged.status_code, 200, exchanged.content.decode("utf-8", errors="replace"))
        payload = exchanged.json()
        claims = jwt.decode(
            payload["access_token"], self.public_pem, algorithms=["RS256"],
            audience="https://mcp.eathub.example",
            issuer="https://auth.eathub.example/o",
        )
        self.assertEqual(claims["scope"], "employees:role:update")

        rotated = self.client.post(
            "/o/token/",
            {
                "grant_type": "refresh_token",
                "refresh_token": payload["refresh_token"],
                "client_id": self.oauth_client.client_id,
                "resource": "https://mcp.eathub.example",
            },
        )
        self.assertEqual(rotated.status_code, 200, rotated.content.decode("utf-8", errors="replace"))
        rotated_claims = jwt.decode(
            rotated.json()["access_token"], self.public_pem, algorithms=["RS256"],
            audience="https://mcp.eathub.example",
            issuer="https://auth.eathub.example/o",
        )
        self.assertEqual(rotated_claims["scope"], "employees:role:update")

    def test_registry_can_issue_and_refresh_employee_deactivation_scope(self):
        import jwt

        payload = self._authorize_and_exchange(scope="employees:deactivate")
        claims = jwt.decode(
            payload["access_token"], self.public_pem, algorithms=["RS256"],
            audience="https://mcp.eathub.example",
            issuer="https://auth.eathub.example/o",
        )
        self.assertEqual(claims["scope"], "employees:deactivate")

        rotated = self.client.post(
            "/o/token/",
            {
                "grant_type": "refresh_token",
                "refresh_token": payload["refresh_token"],
                "client_id": self.oauth_client.client_id,
                "resource": "https://mcp.eathub.example",
            },
        )
        self.assertEqual(rotated.status_code, 200, rotated.content.decode("utf-8", errors="replace"))
        rotated_claims = jwt.decode(
            rotated.json()["access_token"], self.public_pem, algorithms=["RS256"],
            audience="https://mcp.eathub.example",
            issuer="https://auth.eathub.example/o",
        )
        self.assertEqual(rotated_claims["scope"], "employees:deactivate")

    def test_replayed_rotated_refresh_token_is_rejected_and_revokes_family(self):
        from oauth2_provider.models import AccessToken

        payload = self._authorize_and_exchange()
        original_refresh = payload["refresh_token"]
        rotated = self.client.post(
            "/o/token/",
            {
                "grant_type": "refresh_token",
                "refresh_token": original_refresh,
                "client_id": self.oauth_client.client_id,
                "resource": "https://mcp.eathub.example",
            },
        )
        self.assertEqual(rotated.status_code, 200, rotated.content.decode("utf-8", errors="replace"))
        self.assertNotEqual(rotated.json()["refresh_token"], original_refresh)

        replay = self.client.post(
            "/o/token/",
            {
                "grant_type": "refresh_token",
                "refresh_token": original_refresh,
                "client_id": self.oauth_client.client_id,
                "resource": "https://mcp.eathub.example",
            },
        )
        self.assertEqual(replay.status_code, 400, replay.content.decode("utf-8", errors="replace"))
        self.assertFalse(AccessToken.objects.filter(application=self.application).exists())

    def test_disabling_registry_client_revokes_access_and_refresh_before_next_refresh(self):
        from mcp_oauth_server.client_lifecycle import disable_client
        from mcp_oauth_server.models import OAuthClient
        from oauth2_provider.models import AccessToken, RefreshToken

        payload = self._authorize_and_exchange()
        self.assertTrue(AccessToken.objects.filter(application=self.application).exists())
        self.assertTrue(RefreshToken.objects.filter(application=self.application).exists())

        disabled = disable_client(
            actor=self.operator,
            client_id=self.oauth_client.client_id,
            reason="Registry integration test disablement",
        )
        self.assertEqual(disabled.status, OAuthClient.Status.DISABLED)
        self.assertFalse(AccessToken.objects.filter(application=self.application).exists())
        self.assertFalse(RefreshToken.objects.filter(application=self.application).exists())

        refresh = self.client.post(
            "/o/token/",
            {
                "grant_type": "refresh_token",
                "refresh_token": payload["refresh_token"],
                "client_id": self.oauth_client.client_id,
                "resource": "https://mcp.eathub.example",
            },
        )
        self.assertEqual(refresh.status_code, 400, refresh.content.decode("utf-8", errors="replace"))


    def test_token_issuer_rejects_drifted_dot_application_projection(self):
        from types import SimpleNamespace
        from oauthlib.oauth2.rfc6749.errors import FatalClientError
        from mcp_oauth_spike.jwt_issuer import issue_member_access_token

        self.application.redirect_uris = "https://attacker.example/callback"
        self.application.save(update_fields=["redirect_uris"])
        request = SimpleNamespace(
            user=self.member,
            client=self.application,
            resource=["https://mcp.eathub.example"],
        )
        with self.assertRaises(FatalClientError):
            issue_member_access_token(
                {"expires_in": 300, "scope": "eathub:mcp:read"},
                request,
            )
