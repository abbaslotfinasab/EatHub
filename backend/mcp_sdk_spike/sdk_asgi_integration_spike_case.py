"""Real MCP SDK ↔ EatHub adapter ↔ ASGI factory integration check.

Runs only in the isolated MCP SDK compatibility workflow; it does not expose
or mount a production endpoint.
"""
from unittest import IsolatedAsyncioTestCase
from unittest.mock import Mock

from mcp_runtime.sdk_app import build_mcp_sdk_asgi_app
from mcp_sdk_spike.capability_adapter import McpCapabilityAdapter


class McpSdkAsgiIntegrationTests(IsolatedAsyncioTestCase):
    async def test_real_sdk_server_builds_streamable_http_app_with_lifespan(self):
        # Empty publication list keeps this test focused on the real SDK
        # Server/transport composition rather than capability business logic.
        adapter = McpCapabilityAdapter(
            registry=Mock(),
            dispatcher=Mock(),
            context_factory=Mock(),
            schema_validator=Mock(),
            oauth_scope_policy=Mock(),
            publication_allowlist={},
        )

        app = build_mcp_sdk_asgi_app(
            capability_adapter=adapter,
            path="/mcp/integration",
        )

        # The real SDK returns its Starlette-compatible Streamable HTTP app.
        self.assertTrue(callable(getattr(app, "__call__", None)))
        router = getattr(app, "router", None)
        self.assertIsNotNone(router)
        self.assertTrue(callable(getattr(router, "lifespan_context", None)))

        # Entering/exiting the actual SDK lifespan catches interface and
        # lifecycle mismatches that a fake server cannot detect.
        async with router.lifespan_context(app):
            self.assertIsNotNone(app)
