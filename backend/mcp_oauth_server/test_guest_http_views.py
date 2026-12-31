import base64
import hashlib
import json
import re
from types import SimpleNamespace
from unittest.mock import patch
from urllib.parse import urlencode

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from django.test import RequestFactory, TestCase, override_settings
from django.utils import timezone

from mcp_oauth_server.config import load_issuer_config
from mcp_oauth_server.guest_http_views import (
    create_guest_authorization_view,
    create_guest_token_view,
)
from accounts.models import Business
from table_context.models import (
    GuestOAuthAuthorizationCode,
    GuestOAuthAuthorizationTransaction,
    Table,
    TableHandoffCode,
    TableSession,
)
from table_context.services import issue_qr_credential, resolve_qr_token


@override_settings(
    TABLE_CONTEXT_HMAC_KEYS={"v1": "k" * 32},
    TABLE_CONTEXT_ACTIVE_HMAC_KEY_VERSION="v1",
)
class GuestOAuthHttpViewTests(TestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        private = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        pem = private.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
        cls.issuer_config = load_issuer_config({
            "MCP_OAUTH_ISSUER": "https://auth.eathub.test",
            "MCP_OAUTH_RESOURCE_AUDIENCE": "https://mcp.eathub.test",
            "MCP_OAUTH_SIGNING_PRIVATE_KEY": pem,
            "MCP_OAUTH_SIGNING_KEY_ID": "guest-http-test-key",
            "MCP_OAUTH_ACCESS_TOKEN_TTL_SECONDS": 300,
        })

    def setUp(self):
        self.factory = RequestFactory()
        self.client_id = "guest-chatgpt"
        self.redirect_uri = "https://chatgpt.com/aip/eathub/callback?existing=value"
        self.resource = "https://mcp.eathub.test"
        self.registry = {self.client_id: (self.redirect_uri,)}

    def authorization_view(self):
        return create_guest_authorization_view(
            registered_clients=self.registry,
            expected_resource=self.resource,
            rate_limit_check=lambda _request, _action: True,
        )

    def test_authorize_get_creates_short_lived_transaction_and_secure_browser_cookie(self):
        params = {
            "response_type": "code",
            "client_id": self.client_id,
            "redirect_uri": self.redirect_uri,
            "state": "opaque-state-value",
            "code_challenge": "A" * 43,
            "code_challenge_method": "S256",
            "scope": "guest.menu.read",
            "resource": self.resource,
        }
        request = self.factory.get("/oauth/authorize/?" + urlencode(params))
        response = self.authorization_view()(request)

        self.assertEqual(response.status_code, 200)
        self.assertIn(b'name="handoff_code"', response.content)
        self.assertEqual(GuestOAuthAuthorizationTransaction.objects.count(), 1)
        record = GuestOAuthAuthorizationTransaction.objects.get()
        cookie = response.cookies[f"eathub_guest_oauth_binding_{record.pk}"]
        self.assertTrue(cookie["secure"])
        self.assertTrue(cookie["httponly"])
        self.assertEqual(cookie["samesite"], "Strict")
        self.assertEqual(cookie["max-age"], 300)
        self.assertEqual(response["Cache-Control"], "no-store")
        self.assertEqual(response["Referrer-Policy"], "no-referrer")

    def test_authorize_rejects_duplicate_and_unregistered_redirect_parameters(self):
        params = [
            ("response_type", "code"),
            ("client_id", self.client_id),
            ("redirect_uri", self.redirect_uri),
            ("state", "state"),
            ("state", "attacker-state"),
            ("code_challenge", "A" * 43),
            ("code_challenge_method", "S256"),
            ("scope", "guest.menu.read"),
            ("resource", self.resource),
        ]
        response = self.authorization_view()(
            self.factory.get("/oauth/authorize/?" + urlencode(params))
        )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(GuestOAuthAuthorizationTransaction.objects.count(), 0)

        params = {
            "response_type": "code",
            "client_id": self.client_id,
            "redirect_uri": "https://attacker.example/callback",
            "state": "state",
            "code_challenge": "A" * 43,
            "code_challenge_method": "S256",
            "scope": "guest.menu.read",
            "resource": self.resource,
        }
        response = self.authorization_view()(
            self.factory.get("/oauth/authorize/?" + urlencode(params))
        )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(GuestOAuthAuthorizationTransaction.objects.count(), 0)

    def test_token_endpoint_is_post_only_and_csrf_exempt_for_public_pkce_clients(self):
        view = create_guest_token_view(
            registered_clients=self.registry,
            issuer_config=self.issuer_config,
            rate_limit_check=lambda _request, _action: True,
        )
        self.assertTrue(getattr(view, "csrf_exempt", False))
        response = view(self.factory.get("/oauth/token/"))
        self.assertEqual(response.status_code, 405)
        self.assertEqual(response["Allow"], "POST")
        self.assertEqual(response["Cache-Control"], "no-store")

    def test_token_endpoint_rejects_duplicate_fields(self):
        view = create_guest_token_view(
            registered_clients=self.registry,
            issuer_config=self.issuer_config,
            rate_limit_check=lambda _request, _action: True,
        )
        body = urlencode([
            ("grant_type", "authorization_code"),
            ("code", "C" * 43),
            ("client_id", self.client_id),
            ("redirect_uri", self.redirect_uri),
            ("code_verifier", "V" * 43),
            ("code_verifier", "W" * 43),
        ])
        response = view(self.factory.post(
            "/oauth/token/",
            data=body,
            content_type="application/x-www-form-urlencoded",
        ))
        self.assertEqual(response.status_code, 400)
        self.assertEqual(json.loads(response.content), {"error": "invalid_grant"})

    @patch("mcp_oauth_server.guest_http_views.issue_guest_access_token_from_authorization_code")
    def test_token_endpoint_returns_only_access_token_fields(self, issue):
        issue.return_value = SimpleNamespace(
            access_token="signed-guest-jwt",
            token_type="Bearer",
            expires_in=180,
        )
        view = create_guest_token_view(
            registered_clients=self.registry,
            issuer_config=self.issuer_config,
            rate_limit_check=lambda _request, _action: True,
        )
        response = view(self.factory.post(
            "/oauth/token/",
            data=urlencode({
                "grant_type": "authorization_code",
                "code": "C" * 43,
                "client_id": self.client_id,
                "redirect_uri": self.redirect_uri,
                "code_verifier": "V" * 43,
            }),
            content_type="application/x-www-form-urlencoded",
        ))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(json.loads(response.content), {
            "access_token": "signed-guest-jwt",
            "token_type": "Bearer",
            "expires_in": 180,
        })
        issue.assert_called_once()
        self.assertEqual(response["Cache-Control"], "no-store")
        self.assertEqual(response["Pragma"], "no-cache")

    def test_rate_limiter_blocks_authorize_and_token_requests(self):
        authorize = create_guest_authorization_view(
            registered_clients=self.registry,
            expected_resource=self.resource,
            rate_limit_check=lambda _request, _action: False,
        )
        response = authorize(self.factory.get("/oauth/authorize/"))
        self.assertEqual(response.status_code, 429)
        self.assertEqual(response["Retry-After"], "60")
        self.assertEqual(GuestOAuthAuthorizationTransaction.objects.count(), 0)

        token = create_guest_token_view(
            registered_clients=self.registry,
            issuer_config=self.issuer_config,
            rate_limit_check=lambda _request, _action: False,
        )
        response = token(self.factory.post("/oauth/token/"))
        self.assertEqual(response.status_code, 429)
        self.assertEqual(response["Retry-After"], "60")

    def test_rate_limiter_exception_fails_closed(self):
        view = create_guest_token_view(
            registered_clients=self.registry,
            issuer_config=self.issuer_config,
            rate_limit_check=lambda _request, _action: (_ for _ in ()).throw(RuntimeError("limiter unavailable")),
        )
        response = view(self.factory.post("/oauth/token/"))
        self.assertEqual(response.status_code, 429)

    def test_guest_authorize_approval_and_token_exchange_end_to_end(self):
        business = Business.objects.create(name="Guest OAuth HTTP Integration")
        table = Table.objects.create(business=business, label="HTTP-OAUTH")
        qr = issue_qr_credential(business_id=business.pk, table_id=table.pk)
        resolved = resolve_qr_token(qr.raw_token)

        verifier = "v" * 43
        challenge = base64.urlsafe_b64encode(
            hashlib.sha256(verifier.encode("ascii")).digest()
        ).rstrip(b"=").decode("ascii")
        state = "integration-state-value"

        authorize = self.authorization_view()
        params = {
            "response_type": "code",
            "client_id": self.client_id,
            "redirect_uri": self.redirect_uri,
            "state": state,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
            "scope": "guest.menu.read",
            "resource": self.resource,
        }
        get_request = self.factory.get(
            "/oauth/authorize/?" + urlencode(params),
            secure=True,
            HTTP_HOST="testserver",
        )
        get_response = authorize(get_request)
        self.assertEqual(get_response.status_code, 200)

        transaction_record = GuestOAuthAuthorizationTransaction.objects.get()
        binding_cookie_name = f"eathub_guest_oauth_binding_{transaction_record.pk}"
        binding_cookie = get_response.cookies[binding_cookie_name].value
        csrf_cookie = get_response.cookies["csrftoken"].value
        csrf_token = re.search(
            r'name="csrfmiddlewaretoken" value="([^"]+)"',
            get_response.content.decode("utf-8"),
        ).group(1)

        approval_request = self.factory.post(
            "/oauth/authorize/",
            data=urlencode({
                "transaction_id": str(transaction_record.pk),
                "state": state,
                "handoff_code": resolved.handoff_code,
                "csrfmiddlewaretoken": csrf_token,
            }),
            content_type="application/x-www-form-urlencoded",
            secure=True,
            HTTP_HOST="testserver",
            HTTP_REFERER="https://testserver/oauth/authorize/",
        )
        approval_request.COOKIES[binding_cookie_name] = binding_cookie
        approval_request.COOKIES["csrftoken"] = csrf_cookie
        approval_response = authorize(approval_request)

        self.assertEqual(approval_response.status_code, 302)
        self.assertNotIn(resolved.handoff_code, approval_response["Location"])
        self.assertIn("existing=value", approval_response["Location"])
        self.assertIn("state=" + state, approval_response["Location"])

        code_record = GuestOAuthAuthorizationCode.objects.get(
            authorization_transaction=transaction_record
        )
        self.assertIsNotNone(transaction_record.__class__.objects.get(
            pk=transaction_record.pk
        ).approved_at)

        token_view = create_guest_token_view(
            registered_clients=self.registry,
            issuer_config=self.issuer_config,
            rate_limit_check=lambda _request, _action: True,
        )
        token_response = token_view(self.factory.post(
            "/oauth/token/",
            data=urlencode({
                "grant_type": "authorization_code",
                "code": re.search(r"[?&]code=([^&]+)", approval_response["Location"]).group(1),
                "client_id": self.client_id,
                "redirect_uri": self.redirect_uri,
                "code_verifier": verifier,
            }),
            content_type="application/x-www-form-urlencoded",
        ))
        self.assertEqual(token_response.status_code, 200)
        token_payload = json.loads(token_response.content)
        self.assertEqual(set(token_payload), {"access_token", "token_type", "expires_in"})
        self.assertEqual(token_payload["token_type"], "Bearer")
        self.assertTrue(token_payload["access_token"])

        code_record.refresh_from_db()
        session = TableSession.objects.get(pk=resolved.table_session_id)
        handoff = TableHandoffCode.objects.get(table_session=session)
        transaction_record.refresh_from_db()
        self.assertIsNotNone(code_record.consumed_at)
        self.assertIsNotNone(transaction_record.completed_at)
        self.assertIsNotNone(handoff.consumed_at)
        self.assertIsNotNone(session.session_token_digest)
