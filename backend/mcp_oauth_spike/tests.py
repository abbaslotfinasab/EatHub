"""Compatibility and security-configuration checks for the DOT spike.

These tests do not certify OAuth flows, JWT issuance, MCP token verification,
account linking, or production readiness.
"""

import os
from unittest import skipUnless

from django.conf import settings
from django.test import SimpleTestCase, TestCase


@skipUnless(
    os.environ.get("DJANGO_SETTINGS_MODULE") == "EatHub.settings_mcp_oauth_spike",
    "OAuth provider compatibility tests run only with isolated spike settings.",
)
class OAuthAuthorizationServerMetadataTests(SimpleTestCase):
    def test_metadata_endpoint_is_available(self):
        response = self.client.get("/o/.well-known/oauth-authorization-server")

        self.assertEqual(response.status_code, 200)
        metadata = response.json()
        self.assertTrue(metadata["issuer"].endswith("/o"))
        self.assertTrue(metadata["authorization_endpoint"].endswith("/o/authorize/"))
        self.assertTrue(metadata["token_endpoint"].endswith("/o/token/"))

    def test_authorization_code_metadata_advertises_s256_pkce(self):
        response = self.client.get("/o/.well-known/oauth-authorization-server")

        self.assertEqual(response.status_code, 200)
        metadata = response.json()
        self.assertIn("authorization_code", metadata["grant_types_supported"])
        self.assertEqual(metadata["code_challenge_methods_supported"], ["S256"])

    def test_refresh_tokens_rotate_and_reuse_protection_is_enabled(self):
        provider = settings.OAUTH2_PROVIDER

        self.assertTrue(provider["ROTATE_REFRESH_TOKEN"])
        self.assertTrue(provider["REFRESH_TOKEN_REUSE_PROTECTION"])
        self.assertTrue(provider["COMPLIANT_BCP_RFC9700_REFRESH_TOKEN"])

    def test_bearer_tokens_are_redacted_at_rest_without_refresh_grace(self):
        provider = settings.OAUTH2_PROVIDER

        self.assertTrue(provider["COMPLIANT_BCP_RFC9700_TOKEN_STORAGE"])
        self.assertEqual(provider["REFRESH_TOKEN_GRACE_PERIOD_SECONDS"], 0)

    def test_pkce_is_required_and_plain_method_is_rejected(self):
        provider = settings.OAUTH2_PROVIDER

        self.assertTrue(provider["PKCE_REQUIRED"])
        self.assertTrue(provider["COMPLIANT_BCP_RFC9700_PKCE_METHOD"])
        self.assertTrue(provider["COMPLIANT_BCP_RFC9700_PKCE_REQUIRED"])

    def test_oauth_server_publishes_only_reviewed_granular_member_scopes(self):
        self.assertEqual(
            set(settings.OAUTH2_PROVIDER["SCOPES"]),
            {"eathub:mcp:read", "business:create", "business:profile:update", "employees:deactivate"},
        )
        self.assertNotIn("eathub:menu:search", settings.OAUTH2_PROVIDER["SCOPES"])
        self.assertNotIn("eathub:mcp:write", settings.OAUTH2_PROVIDER["SCOPES"])


@skipUnless(os.environ.get("DJANGO_SETTINGS_MODULE") == "EatHub.settings_mcp_oauth_spike", "OAuth Toolkit is installed only in the isolated OAuth CI job")
class RFC9068MemberTokenConstructionTests(SimpleTestCase):
    """Exercise claim construction without a committed signing key."""

    def setUp(self):
        from datetime import datetime, timezone
        from types import SimpleNamespace
        from django.test import override_settings

        self._override = override_settings(
            MCP_OAUTH_JWT_ISSUER="https://auth.eathub.example/o",
            MCP_OAUTH_JWT_RESOURCE_AUDIENCE="https://mcp.eathub.example",
            MCP_OAUTH_JWT_KEY_ID="ci-test-key",
            MCP_OAUTH_PERSISTED_SIGNING_ENABLED=True,
            MCP_OAUTH_CLIENT_ENABLED={"public-client-123": True},
            MCP_OAUTH_CLIENT_SCOPE_POLICY={
                "public-client-123": (
                    "eathub:mcp:read",
                    "business:create",
                    "business:profile:update",
                    "employees:deactivate",
                ),
            },
        )
        self._override.enable()
        self.addCleanup(self._override.disable)
        self.now = datetime(2026, 12, 10, 12, 0, tzinfo=timezone.utc)
        self.request = SimpleNamespace(
            user=SimpleNamespace(pk=42, is_authenticated=True, is_active=True),
            client=SimpleNamespace(client_id="public-client-123"),
            resource=["https://mcp.eathub.example"],
        )
        self.token = {"expires_in": 900, "scope": "eathub:mcp:read"}

    def test_issues_at_jwt_with_only_trusted_oauth_context(self):
        from unittest.mock import patch
        from cryptography.hazmat.primitives.asymmetric import rsa
        from mcp_oauth_server.signing import SigningKey
        from mcp_oauth_spike.jwt_issuer import issue_member_access_token

        signing_key = SigningKey(
            "ci-test-key",
            rsa.generate_private_key(public_exponent=65537, key_size=2048),
        )
        with (
            patch(
                "mcp_oauth_spike.jwt_issuer.load_active_signing_key_from_store",
                return_value=signing_key,
            ) as load_key,
            patch(
                "mcp_oauth_spike.jwt_issuer.sign_access_token",
                return_value="signed.jwt.value",
            ) as sign,
        ):
            result = issue_member_access_token(self.token, self.request, now=self.now)

        self.assertEqual(result, "signed.jwt.value")
        load_key.assert_called_once_with(key_id="ci-test-key")
        claims, actual_key = sign.call_args.args
        self.assertIs(actual_key, signing_key)
        self.assertEqual(claims["iss"], "https://auth.eathub.example/o")
        self.assertEqual(claims["aud"], "https://mcp.eathub.example")
        self.assertEqual(claims["sub"], "42")
        self.assertEqual(claims["client_id"], "public-client-123")
        self.assertEqual(claims["scope"], "eathub:mcp:read")
        self.assertEqual(claims["iat"], int(self.now.timestamp()))
        self.assertEqual(claims["exp"] - claims["iat"], 900)
        self.assertEqual(claims["token_use"], "access")
        self.assertEqual(sign.call_args.kwargs, {
            "issuer": "https://auth.eathub.example/o",
            "resource_audience": "https://mcp.eathub.example",
            "max_lifetime_seconds": 900,
            "now": int(self.now.timestamp()),
        })

    def test_real_rs256_signature_verifies_with_public_key(self):
        from datetime import datetime, timezone
        from cryptography.hazmat.primitives import serialization
        from cryptography.hazmat.primitives.asymmetric import rsa
        from django.test import override_settings
        import jwt
        from mcp_oauth_spike.jwt_issuer import issue_member_access_token

        private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        private_pem = private_key.private_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PrivateFormat.PKCS8,
            encryption_algorithm=serialization.NoEncryption(),
        )
        public_pem = private_key.public_key().public_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PublicFormat.SubjectPublicKeyInfo,
        )

        issued_at = datetime.now(timezone.utc)
        from unittest.mock import patch
        from mcp_oauth_server.signing import SigningKey
        with patch(
            "mcp_oauth_spike.jwt_issuer.load_active_signing_key_from_store",
            return_value=SigningKey("ci-test-key", private_key),
        ):
            encoded = issue_member_access_token(self.token, self.request, now=issued_at)

        header = jwt.get_unverified_header(encoded)
        self.assertEqual(header["alg"], "RS256")
        self.assertEqual(header["typ"], "at+jwt")
        self.assertEqual(header["kid"], "ci-test-key")

        claims = jwt.decode(
            encoded,
            public_pem,
            algorithms=["RS256"],
            audience="https://mcp.eathub.example",
            issuer="https://auth.eathub.example/o",
        )
        self.assertEqual(claims["sub"], "42")
        self.assertEqual(claims["client_id"], "public-client-123")
        self.assertEqual(claims["scope"], "eathub:mcp:read")
        self.assertEqual(claims["token_use"], "access")
        self.assertEqual(claims["iat"], int(issued_at.timestamp()))
        self.assertEqual(claims["exp"] - claims["iat"], 900)
        self.assertTrue(claims["jti"])

    def test_rejects_missing_or_ambiguous_resource_audience(self):
        from oauthlib.oauth2.rfc6749.errors import FatalClientError
        from mcp_oauth_spike.jwt_issuer import issue_member_access_token

        for resource in (None, [], ["https://one.example", "https://two.example"]):
            with self.subTest(resource=resource):
                self.request.resource = resource
                with self.assertRaises(FatalClientError):
                    issue_member_access_token(self.token, self.request, now=self.now)

    def test_rejects_unconfigured_resource_audience(self):
        from oauthlib.oauth2.rfc6749.errors import FatalClientError
        from mcp_oauth_spike.jwt_issuer import issue_member_access_token

        self.request.resource = ["https://attacker-controlled.example"]
        with self.assertRaises(FatalClientError):
            issue_member_access_token(self.token, self.request, now=self.now)

    def test_rejects_missing_configured_resource_audience(self):
        from django.test import override_settings
        from oauthlib.oauth2.rfc6749.errors import FatalClientError
        from mcp_oauth_spike.jwt_issuer import issue_member_access_token

        with override_settings(MCP_OAUTH_JWT_RESOURCE_AUDIENCE=""):
            with self.assertRaises(FatalClientError):
                issue_member_access_token(self.token, self.request, now=self.now)


    def test_removed_client_scope_cannot_be_reissued(self):
        from oauthlib.oauth2.rfc6749.errors import FatalClientError
        from django.test import override_settings
        from mcp_oauth_spike.jwt_issuer import issue_member_access_token

        with override_settings(MCP_OAUTH_CLIENT_SCOPE_POLICY={}):
            with self.assertRaises(FatalClientError):
                issue_member_access_token(self.token, self.request, now=self.now)

    def test_removed_granular_client_scope_cannot_be_reissued_on_refresh(self):
        from oauthlib.oauth2.rfc6749.errors import FatalClientError
        from django.test import override_settings
        from mcp_oauth_spike.jwt_issuer import issue_member_access_token

        self.token["scope"] = "business:create"
        with override_settings(
            MCP_OAUTH_CLIENT_SCOPE_POLICY={
                "public-client-123": ("eathub:mcp:read",),
            }
        ):
            with self.assertRaises(FatalClientError):
                issue_member_access_token(self.token, self.request, now=self.now)

    def test_disabled_client_cannot_receive_member_access_token(self):
        from oauthlib.oauth2.rfc6749.errors import FatalClientError
        from django.test import override_settings
        from mcp_oauth_spike.jwt_issuer import issue_member_access_token

        with override_settings(MCP_OAUTH_CLIENT_ENABLED={self.request.client.client_id: False}):
            with self.assertRaises(FatalClientError):
                issue_member_access_token(self.token, self.request, now=self.now)

    def test_member_issuer_rejects_guest_write_unknown_empty_and_multiple_scopes(self):
        from oauthlib.oauth2.rfc6749.errors import FatalClientError
        from mcp_oauth_spike.jwt_issuer import issue_member_access_token

        for scope in (
            "eathub:menu:search",
            "eathub:mcp:write",
            "eathub:mcp:read eathub:menu:search",
            "eathub:mcp:read eathub:mcp:write",
            "business:create business:profile:update",
            "eathub:unknown",
            "",
            "   ",
        ):
            with self.subTest(scope=scope):
                self.token["scope"] = scope
                with self.assertRaises(FatalClientError):
                    issue_member_access_token(self.token, self.request, now=self.now)

    def test_member_issuer_accepts_each_explicit_granular_scope_individually(self):
        from unittest.mock import patch
        from cryptography.hazmat.primitives.asymmetric import rsa
        from mcp_oauth_server.signing import SigningKey
        from mcp_oauth_spike.jwt_issuer import issue_member_access_token

        signing_key = SigningKey(
            "ci-test-key",
            rsa.generate_private_key(public_exponent=65537, key_size=2048),
        )
        for scope in ("eathub:mcp:read", "business:create", "business:profile:update", "employees:deactivate"):
            with self.subTest(scope=scope):
                self.token["scope"] = scope
                with (
                    patch(
                        "mcp_oauth_spike.jwt_issuer.load_active_signing_key_from_store",
                        return_value=signing_key,
                    ),
                    patch("mcp_oauth_spike.jwt_issuer.sign_access_token", return_value="signed.jwt"),
                ):
                    self.assertEqual(
                        issue_member_access_token(self.token, self.request, now=self.now),
                        "signed.jwt",
                    )

    def test_rejects_non_https_resource_and_issuer(self):
        from oauthlib.oauth2.rfc6749.errors import FatalClientError
        from django.test import override_settings
        from mcp_oauth_spike.jwt_issuer import issue_member_access_token

        self.request.resource = ["http://mcp.eathub.example"]
        with self.assertRaises(FatalClientError):
            issue_member_access_token(self.token, self.request, now=self.now)

        self.request.resource = ["https://mcp.eathub.example"]
        with override_settings(MCP_OAUTH_JWT_ISSUER="http://auth.eathub.example/o"):
            with self.assertRaises(FatalClientError):
                issue_member_access_token(self.token, self.request, now=self.now)

    def test_rejects_inactive_member_and_oversized_lifetime(self):
        from oauthlib.oauth2.rfc6749.errors import FatalClientError
        from mcp_oauth_spike.jwt_issuer import issue_member_access_token

        self.request.user.is_active = False
        with self.assertRaises(FatalClientError):
            issue_member_access_token(self.token, self.request, now=self.now)

        self.request.user.is_active = True
        self.token["expires_in"] = 901
        with self.assertRaises(FatalClientError):
            issue_member_access_token(self.token, self.request, now=self.now)


    def test_validator_rejects_non_member_grant_types_and_delegates_storage(self):
        from types import SimpleNamespace
        from unittest.mock import patch
        from oauthlib.oauth2.rfc6749.errors import FatalClientError
        from oauth2_provider.oauth2_validators import OAuth2Validator
        from mcp_oauth_spike.jwt_issuer import EatHubMemberJWTValidator

        validator = EatHubMemberJWTValidator()
        token = {"expires_in": 900, "scope": "eathub:mcp:read"}
        request = SimpleNamespace(grant_type="authorization_code")

        with (
            patch.object(validator, "_check_and_set_request_resource") as check_resource,
            patch("mcp_oauth_spike.jwt_issuer.issue_member_access_token", return_value="signed.jwt") as issue,
            patch.object(OAuth2Validator, "_save_bearer_token", return_value="persisted") as persist,
        ):
            result = validator._save_bearer_token(token, request)

        self.assertEqual(result, "persisted")
        check_resource.assert_called_once_with(request)
        issue.assert_called_once_with(token, request)
        persist.assert_called_once_with(token, request)

        request.grant_type = "client_credentials"
        with self.assertRaises(FatalClientError):
            validator._save_bearer_token(token, request)


@skipUnless(os.environ.get("DJANGO_SETTINGS_MODULE") == "EatHub.settings_mcp_oauth_spike", "OAuth spike dependencies are installed only in the isolated OAuth CI job")
class AuthorizationCodePKCEFlowTests(TestCase):
    """Exercise DOT's real authorization-code exchange with an RFC 9068 issuer."""

    @classmethod
    def setUpTestData(cls):
        import base64
        from cryptography.hazmat.primitives import serialization
        from cryptography.hazmat.primitives.asymmetric import rsa
        from django.contrib.auth import get_user_model
        from django.test import override_settings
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
            email="oauth-member@example.test",
            password="test-only-password",
            name="OAuth Test Member",
        )
        cls.redirect_uri = "https://client.example.test/callback"
        cls.application = Application.objects.create(
            name="EatHub OAuth PKCE integration test",
            user=cls.user,
            client_type=Application.CLIENT_PUBLIC,
            authorization_grant_type=Application.GRANT_AUTHORIZATION_CODE,
            redirect_uris=cls.redirect_uri,
            skip_authorization=True,
        )
        import base64
        from django.contrib.auth.models import Permission
        from mcp_signing_keys.services import stage_signing_key, activate_signing_key

        cls._signing_settings = override_settings(
            MCP_OAUTH_JWT_ISSUER="https://auth.eathub.example/o",
            MCP_OAUTH_JWT_RESOURCE_AUDIENCE="https://mcp.eathub.example",
            MCP_OAUTH_JWT_KEY_ID="integration-test-key",
            MCP_OAUTH_PERSISTED_SIGNING_ENABLED=True,
            MCP_SIGNING_KEYS_ROOT_KEY=base64.b64encode(b"oauth-db-e2e-root-key-32-bytes!!").decode("ascii"),
            MCP_SIGNING_KEYS_ROOT_KEYRING_JSON="",
            MCP_SIGNING_KEYS_ACTIVE_ROOT_KEY_VERSION="",
        )
        cls._signing_settings.enable()
        permission = Permission.objects.get(
            codename="manage_signing_keys",
            content_type__app_label="mcp_signing_keys",
        )
        cls.user.user_permissions.add(permission)
        numbers = key.public_key().public_numbers()
        encode = lambda value: base64.urlsafe_b64encode(
            value.to_bytes((value.bit_length() + 7) // 8, "big")
        ).rstrip(b"=").decode("ascii")
        public_jwk = {
            "kty": "RSA",
            "use": "sig",
            "alg": "RS256",
            "kid": "integration-test-key",
            "n": encode(numbers.n),
            "e": encode(numbers.e),
        }
        stage_signing_key(
            actor=cls.user,
            key_id="integration-test-key",
            public_jwk=public_jwk,
            private_key_pem=cls.private_pem,
        )
        activate_signing_key(actor=cls.user, key_id="integration-test-key")
        cls._scope_settings = override_settings(
            MCP_OAUTH_CLIENT_ENABLED={cls.application.client_id: True},
            MCP_OAUTH_CLIENT_SCOPE_POLICY={
                cls.application.client_id: (
                    "eathub:mcp:read",
                    "business:create",
                    "business:profile:update",
                    "employees:deactivate",
                ),
            }
        )
        cls._scope_settings.enable()

    @classmethod
    def tearDownClass(cls):
        cls._scope_settings.disable()
        cls._signing_settings.disable()
        super().tearDownClass()

    def setUp(self):
        self.client.force_login(self.user)

    def test_published_member_jwks_uses_database_public_projection(self):
        from mcp_oauth_spike.jwt_issuer import published_member_jwks

        document = published_member_jwks()
        self.assertEqual(len(document["keys"]), 1)
        self.assertEqual(document["keys"][0]["kid"], "integration-test-key")
        self.assertEqual(set(document["keys"][0]), {"kty", "use", "alg", "kid", "n", "e"})

    def test_issuer_fails_closed_when_runtime_root_keyring_is_missing(self):
        from django.test import override_settings
        from mcp_oauth_server.persisted_keys import load_active_signing_key_from_store
        from mcp_oauth_server.signing import SigningConfigurationError

        with override_settings(
            MCP_SIGNING_KEYS_ROOT_KEY="",
            MCP_SIGNING_KEYS_ROOT_KEYRING_JSON="",
            MCP_SIGNING_KEYS_ACTIVE_ROOT_KEY_VERSION="",
        ):
            with self.assertRaises(SigningConfigurationError):
                load_active_signing_key_from_store(key_id="integration-test-key")


    @staticmethod
    def _pkce_pair():
        import base64
        import hashlib
        import secrets

        verifier = secrets.token_urlsafe(64)
        digest = hashlib.sha256(verifier.encode("ascii")).digest()
        challenge = base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")
        return verifier, challenge

    def _authorization_code(self, *, challenge=None, method="S256", resource="https://mcp.eathub.example", scope="eathub:mcp:read"):
        from urllib.parse import parse_qs, urlparse

        params = {
            "response_type": "code",
            "client_id": self.application.client_id,
            "redirect_uri": self.redirect_uri,
            "scope": scope,
            "state": "csrf-resistant-state",
            "resource": resource,
        }
        if challenge is not None:
            params["code_challenge"] = challenge
            params["code_challenge_method"] = method

        response = self.client.get("/o/authorize/", params)
        self.assertEqual(response.status_code, 302, response.content.decode("utf-8", errors="replace"))
        callback = urlparse(response["Location"])
        self.assertEqual(f"{callback.scheme}://{callback.netloc}{callback.path}", self.redirect_uri)
        values = parse_qs(callback.query)
        self.assertEqual(values.get("state"), ["csrf-resistant-state"])
        return values["code"][0]

    def _exchange_code(self, code, verifier, *, redirect_uri=None, resource="https://mcp.eathub.example"):
        return self.client.post(
            "/o/token/",
            {
                "grant_type": "authorization_code",
                "code": code,
                "redirect_uri": redirect_uri or self.redirect_uri,
                "client_id": self.application.client_id,
                "code_verifier": verifier,
                "resource": resource,
            },
        )



    def test_authorization_code_and_refresh_support_each_provisioned_granular_scope(self):
        import jwt

        for scope in ("business:create", "business:profile:update", "employees:deactivate"):
            with self.subTest(scope=scope):
                verifier, challenge = self._pkce_pair()
                code = self._authorization_code(challenge=challenge, scope=scope)
                response = self._exchange_code(code, verifier)
                self.assertEqual(response.status_code, 200, response.content.decode("utf-8", errors="replace"))
                payload = response.json()
                claims = jwt.decode(
                    payload["access_token"],
                    self.public_pem,
                    algorithms=["RS256"],
                    audience="https://mcp.eathub.example",
                    issuer="https://auth.eathub.example/o",
                )
                self.assertEqual(claims["scope"], scope)

                rotated = self._refresh_access_token(payload["refresh_token"])
                self.assertEqual(rotated.status_code, 200, rotated.content.decode("utf-8", errors="replace"))
                rotated_claims = jwt.decode(
                    rotated.json()["access_token"],
                    self.public_pem,
                    algorithms=["RS256"],
                    audience="https://mcp.eathub.example",
                    issuer="https://auth.eathub.example/o",
                )
                self.assertEqual(rotated_claims["scope"], scope)

    def test_member_client_cannot_request_guest_scope(self):
        from urllib.parse import parse_qs, urlparse

        verifier, challenge = self._pkce_pair()
        params = {
            "response_type": "code",
            "client_id": self.application.client_id,
            "redirect_uri": self.redirect_uri,
            "scope": "eathub:menu:search",
            "state": "client-scope-policy-state",
            "code_challenge": challenge,
            "code_challenge_method": "S256",
            "resource": "https://mcp.eathub.example",
        }
        response = self.client.get("/o/authorize/", params)
        self.assertEqual(response.status_code, 302)
        error = parse_qs(urlparse(response["Location"]).query)
        self.assertEqual(error.get("error"), ["invalid_scope"])
        self.assertEqual(error.get("state"), ["client-scope-policy-state"])

    def test_member_client_cannot_request_unprovisioned_business_write_scope(self):
        from django.test import override_settings
        from urllib.parse import parse_qs, urlparse

        verifier, challenge = self._pkce_pair()
        params = {
            "response_type": "code",
            "client_id": self.application.client_id,
            "redirect_uri": self.redirect_uri,
            "scope": "business:profile:update",
            "state": "unprovisioned-business-scope",
            "code_challenge": challenge,
            "code_challenge_method": "S256",
            "resource": "https://mcp.eathub.example",
        }
        with override_settings(
            MCP_OAUTH_CLIENT_SCOPE_POLICY={
                self.application.client_id: ("eathub:mcp:read",),
            }
        ):
            response = self.client.get("/o/authorize/", params)
        self.assertEqual(response.status_code, 302)
        error = parse_qs(urlparse(response["Location"]).query)
        self.assertEqual(error.get("error"), ["invalid_scope"])
        self.assertEqual(error.get("state"), ["unprovisioned-business-scope"])

    def test_unregistered_redirect_uri_is_rejected(self):
        params = {
            "response_type": "code",
            "client_id": self.application.client_id,
            "redirect_uri": "https://attacker.example.test/callback",
            "scope": "eathub:mcp:read",
            "state": "redirect-uri-policy-state",
        }
        response = self.client.get("/o/authorize/", params)
        self.assertEqual(response.status_code, 400)

    def test_unprovisioned_client_has_no_available_scopes(self):
        from mcp_oauth_spike.scopes import EatHubClientScopes
        from oauth2_provider.models import Application

        other = Application.objects.create(
            name="Unprovisioned OAuth client",
            user=self.user,
            client_type=Application.CLIENT_PUBLIC,
            authorization_grant_type=Application.GRANT_AUTHORIZATION_CODE,
            redirect_uris="https://unprovisioned.example.test/callback",
            skip_authorization=True,
        )
        backend = EatHubClientScopes()
        self.assertEqual(backend.get_available_scopes(application=other), [])
        self.assertEqual(backend.get_default_scopes(application=other), [])

    def test_authorization_code_pkce_exchange_issues_resource_bound_member_jwt(self):
        import jwt
        from oauth2_provider.models import AccessToken

        verifier, challenge = self._pkce_pair()
        code = self._authorization_code(challenge=challenge)
        response = self._exchange_code(code, verifier)

        self.assertEqual(response.status_code, 200, response.content.decode("utf-8", errors="replace"))
        payload = response.json()
        access_token = payload["access_token"]
        header = jwt.get_unverified_header(access_token)
        self.assertEqual(header, {"alg": "RS256", "typ": "at+jwt", "kid": "integration-test-key"})

        claims = jwt.decode(
            access_token,
            self.public_pem,
            algorithms=["RS256"],
            audience="https://mcp.eathub.example",
            issuer="https://auth.eathub.example/o",
        )
        self.assertEqual(claims["sub"], str(self.user.pk))
        self.assertEqual(claims["client_id"], self.application.client_id)
        self.assertEqual(claims["principal_kind"], "restaurant_member")
        self.assertEqual(claims["scope"], "eathub:mcp:read")
        self.assertEqual(claims["token_use"], "access")
        self.assertEqual(payload["token_type"].lower(), "bearer")
        self.assertTrue(payload.get("refresh_token"))

        stored = AccessToken.objects.get(user=self.user, application=self.application)
        self.assertNotEqual(stored.token, access_token)
        self.assertFalse(AccessToken.objects.filter(token=access_token).exists())

        replay = self._exchange_code(code, verifier)
        self.assertEqual(replay.status_code, 400)
        self.assertEqual(replay.json().get("error"), "invalid_grant")

    def _refresh_access_token(self, refresh_token):
        return self.client.post(
            "/o/token/",
            {
                "grant_type": "refresh_token",
                "refresh_token": refresh_token,
                "client_id": self.application.client_id,
                "resource": "https://mcp.eathub.example",
            },
        )

    def test_disabling_client_revokes_existing_refresh_family(self):
        from django.test import override_settings
        from oauth2_provider.models import AccessToken, RefreshToken

        verifier, challenge = self._pkce_pair()
        code = self._authorization_code(challenge=challenge)
        issued = self._exchange_code(code, verifier)
        self.assertEqual(issued.status_code, 200, issued.content.decode("utf-8", errors="replace"))
        refresh_value = issued.json()["refresh_token"]
        access_value = issued.json()["access_token"]

        refresh = RefreshToken.objects.get(user=self.user, application=self.application)
        family_id = refresh.token_family
        self.assertTrue(AccessToken.objects.filter(application=self.application).exists())

        with override_settings(MCP_OAUTH_CLIENT_ENABLED={self.application.client_id: False}):
            disabled = self._refresh_access_token(refresh_value)

        self.assertEqual(disabled.status_code, 400)
        self.assertEqual(disabled.json().get("error"), "invalid_grant")
        self.assertFalse(
            RefreshToken.objects.filter(token_family=family_id, revoked__isnull=True).exists()
        )
        self.assertFalse(AccessToken.objects.filter(application=self.application).exists())

        # Re-enabling a client must not resurrect its pre-disable credentials.
        with override_settings(MCP_OAUTH_CLIENT_ENABLED={self.application.client_id: True}):
            replay = self._refresh_access_token(refresh_value)
        self.assertEqual(replay.status_code, 400)
        self.assertEqual(replay.json().get("error"), "invalid_grant")

    def test_refresh_rotation_and_reuse_revokes_the_entire_token_family(self):
        from django.test import override_settings
        from oauth2_provider.models import RefreshToken

        verifier, challenge = self._pkce_pair()
        code = self._authorization_code(challenge=challenge)
        initial_response = self._exchange_code(code, verifier)
        self.assertEqual(
            initial_response.status_code,
            200,
            initial_response.content.decode("utf-8", errors="replace"),
        )
        initial_refresh = initial_response.json()["refresh_token"]

        rotated_response = self._refresh_access_token(initial_refresh)
        self.assertEqual(
            rotated_response.status_code,
            200,
            rotated_response.content.decode("utf-8", errors="replace"),
        )
        rotated_payload = rotated_response.json()
        rotated_refresh = rotated_payload["refresh_token"]
        self.assertNotEqual(rotated_refresh, initial_refresh)
        self.assertTrue(rotated_payload["access_token"].startswith("ey"))

        # The consumed credential remains as a revocation tombstone so DOT can
        # detect reuse; raw refresh credentials must not be stored in plaintext.
        consumed = RefreshToken.objects.get(user=self.user, revoked__isnull=False)
        self.assertNotEqual(consumed.token, initial_refresh)
        self.assertTrue(consumed.token_family)

        replay_response = self._refresh_access_token(initial_refresh)
        self.assertEqual(replay_response.status_code, 400)
        self.assertEqual(replay_response.json().get("error"), "invalid_grant")

        family = RefreshToken.objects.filter(token_family=consumed.token_family)
        self.assertGreaterEqual(family.count(), 2)
        self.assertFalse(family.filter(revoked__isnull=True).exists())

        # Reuse detection compromises the session, not just the replayed row.
        latest_replay = self._refresh_access_token(rotated_refresh)
        self.assertEqual(latest_replay.status_code, 400)
        self.assertEqual(latest_replay.json().get("error"), "invalid_grant")

    def test_wrong_pkce_verifier_is_rejected(self):
        verifier, challenge = self._pkce_pair()
        code = self._authorization_code(challenge=challenge)
        response = self._exchange_code(code, "wrong-" + verifier)

        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json().get("error"), "invalid_grant")

    def test_authorization_rejects_missing_pkce_and_plain_challenge(self):
        from urllib.parse import parse_qs, urlparse

        common = {
            "response_type": "code",
            "client_id": self.application.client_id,
            "redirect_uri": self.redirect_uri,
            "scope": "eathub:mcp:read",
            "state": "pkce-required-state",
        }
        missing = self.client.get("/o/authorize/", common)
        self.assertEqual(missing.status_code, 302)
        missing_error = parse_qs(urlparse(missing["Location"]).query)
        self.assertEqual(missing_error.get("error"), ["invalid_request"])
        self.assertEqual(missing_error.get("state"), ["pkce-required-state"])

        _, challenge = self._pkce_pair()
        plain = self.client.get(
            "/o/authorize/",
            {
                **common,
                "code_challenge": challenge,
                "code_challenge_method": "plain",
            },
        )
        self.assertEqual(plain.status_code, 302)
        plain_error = parse_qs(urlparse(plain["Location"]).query)
        self.assertEqual(plain_error.get("error"), ["invalid_request"])
        self.assertEqual(plain_error.get("state"), ["pkce-required-state"])


    def test_online_activity_check_tracks_dot_access_token_revocation(self):
        import hashlib
        from mcp_oauth_spike.dot_revocation import DotAccessTokenActivityChecker
        from oauth2_provider.models import AccessToken, revoke_access_token

        verifier, challenge = self._pkce_pair()
        code = self._authorization_code(challenge=challenge)
        response = self._exchange_code(code, verifier)
        self.assertEqual(response.status_code, 200, response.content.decode("utf-8", errors="replace"))
        bearer = response.json()["access_token"]

        checker = DotAccessTokenActivityChecker()
        expected = {
            "bearer_token": bearer,
            "expected_client_id": self.application.client_id,
            "expected_audience": "https://mcp.eathub.example",
            "expected_scopes": frozenset({"eathub:mcp:read"}),
        }
        self.assertTrue(checker.is_active(**expected))
        from django.test import override_settings
        with override_settings(MCP_OAUTH_CLIENT_ENABLED={self.application.client_id: False}):
            self.assertFalse(checker.is_active(**expected))
        self.assertFalse(checker.is_active(**{**expected, "expected_client_id": "another-client"}))
        self.assertFalse(checker.is_active(**{**expected, "expected_audience": "https://other.example"}))
        self.assertFalse(checker.is_active(**{**expected, "expected_scopes": frozenset({"eathub:mcp:write"})}))
        self.assertFalse(checker.is_active(**{**expected, "bearer_token": "not-a-token"}))

        checksum = hashlib.sha256(bearer.encode("utf-8")).hexdigest()
        stored = AccessToken.objects.get(token_checksum=checksum)
        self.assertEqual(stored.token, "")
        revoke_access_token(stored)

        self.assertFalse(checker.is_active(**expected))
        self.assertFalse(AccessToken.objects.filter(token_checksum=checksum).exists())


class SharedDotActivityAdapterTests(SimpleTestCase):
    def test_shared_adapter_imports_without_optional_dot_dependency(self):
        from mcp_oauth_server.dot_activity import DotAccessTokenActivityChecker

        self.assertTrue(callable(DotAccessTokenActivityChecker().is_active))

    def test_shared_adapter_rejects_malformed_context_before_database_access(self):
        from mcp_oauth_server.dot_activity import DotAccessTokenActivityChecker

        checker = DotAccessTokenActivityChecker()
        self.assertFalse(checker.is_active(
            bearer_token="",
            expected_client_id="client",
            expected_audience="https://mcp.example",
            expected_scopes=frozenset({"eathub:mcp:read"}),
        ))
        self.assertFalse(checker.is_active(
            bearer_token="opaque",
            expected_client_id="client",
            expected_audience="https://mcp.example",
            expected_scopes={"eathub:mcp:read"},
        ))
        self.assertFalse(checker.is_active(
            bearer_token="opaque",
            expected_client_id="client",
            expected_audience="https://mcp.example",
            expected_scopes=frozenset(),
        ))
