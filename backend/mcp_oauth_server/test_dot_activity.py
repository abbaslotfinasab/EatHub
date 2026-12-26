"""Import-safety tests for the optional DOT online-revocation adapter."""
from django.test import SimpleTestCase


class DotActivityAdapterImportSafetyTests(SimpleTestCase):
    def test_adapter_module_imports_without_loading_optional_dot_package(self):
        from mcp_oauth_server.dot_activity import DotAccessTokenActivityChecker

        self.assertTrue(callable(DotAccessTokenActivityChecker().is_active))

    def test_malformed_validation_context_fails_closed(self):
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
