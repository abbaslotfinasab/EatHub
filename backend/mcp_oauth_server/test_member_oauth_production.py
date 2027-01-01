from unittest.mock import patch

from django.test import SimpleTestCase, override_settings
from oauthlib.oauth2.rfc6749.errors import FatalClientError
from oauth2_provider.oauth2_validators import OAuth2Validator

from mcp_oauth_server.member_oauth import EatHubMemberJWTValidator
from mcp_oauth_server.member_scopes import EatHubClientScopes


class ProductionMemberScopePolicyTests(SimpleTestCase):
    @override_settings(
        OAUTH2_PROVIDER={"SCOPES": {"eathub:mcp:read": "Read"}},
        MCP_OAUTH_CLIENT_ENABLED={"client-a": True},
        MCP_OAUTH_CLIENT_SCOPE_POLICY={"client-a": ["eathub:mcp:read"]},
    )
    def test_only_explicitly_enabled_client_receives_configured_scopes(self):
        client = type("Client", (), {"client_id": "client-a"})()
        self.assertEqual(EatHubClientScopes().get_available_scopes(application=client), ["eathub:mcp:read"])

    @override_settings(
        OAUTH2_PROVIDER={"SCOPES": {"eathub:mcp:read": "Read"}},
        MCP_OAUTH_CLIENT_ENABLED={},
        MCP_OAUTH_CLIENT_SCOPE_POLICY={"client-a": ["eathub:mcp:read"]},
    )
    def test_missing_client_enablement_fails_closed(self):
        client = type("Client", (), {"client_id": "client-a"})()
        self.assertEqual(EatHubClientScopes().get_available_scopes(application=client), [])


class ProductionMemberValidatorTests(SimpleTestCase):
    def test_rejects_unsupported_grant_before_persisting(self):
        validator = EatHubMemberJWTValidator()
        request = type("Request", (), {"grant_type": "client_credentials"})()
        with patch.object(OAuth2Validator, "_save_bearer_token") as persist:
            with self.assertRaises(FatalClientError):
                validator._save_bearer_token({}, request)
        persist.assert_not_called()

    def test_uses_request_bound_signer_then_delegates_dot_persistence(self):
        validator = EatHubMemberJWTValidator()
        request = type("Request", (), {"grant_type": "authorization_code"})()
        with (
            patch.object(validator, "_check_and_set_request_resource") as check_resource,
            patch("mcp_oauth_server.member_oauth.issue_member_access_token", return_value="signed.jwt") as issue,
            patch.object(OAuth2Validator, "_save_bearer_token", return_value="persisted") as persist,
        ):
            token = {"expires_in": 600}
            result = validator._save_bearer_token(token, request)
        check_resource.assert_called_once_with(request)
        issue.assert_called_once_with(token, request)
        self.assertEqual(token["access_token"], "signed.jwt")
        persist.assert_called_once_with(token, request)
        self.assertEqual(result, "persisted")
