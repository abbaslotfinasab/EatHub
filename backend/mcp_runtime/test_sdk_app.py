from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest import TestCase

from mcp_runtime.sdk_app import build_mcp_sdk_asgi_app


class FakeServer:
    def __init__(self):
        self.path = None

    def streamable_http_app(self, *, streamable_http_path):
        self.path = streamable_http_path
        return SimpleNamespace(
            router=SimpleNamespace(lifespan_context=self.lifespan_context),
            server=self,
        )

    @asynccontextmanager
    async def lifespan_context(self, _app):
        yield


class FakeAdapter:
    def __init__(self):
        self.server = FakeServer()

    def build_server(self):
        return self.server


class McpSdkAsgiAppFactoryTests(TestCase):
    def test_builds_sdk_http_app_at_exact_configured_path(self):
        adapter = FakeAdapter()
        app = build_mcp_sdk_asgi_app(capability_adapter=adapter, path="/mcp/v1")
        self.assertIs(app.server, adapter.server)
        self.assertEqual(adapter.server.path, "/mcp/v1")

    def test_supports_explicit_server_factory_for_deterministic_composition(self):
        adapter = object()
        server = FakeServer()
        app = build_mcp_sdk_asgi_app(
            capability_adapter=adapter,
            path="/mcp/v2",
            server_factory=lambda received: server if received is adapter else None,
        )
        self.assertIs(app.server, server)
        self.assertEqual(server.path, "/mcp/v2")

    def test_rejects_non_normalized_paths(self):
        for path in ("/", "mcp/v1", "/mcp//v1", "/mcp/v1/", "/mcp?v=1", "/mcp#x"):
            with self.subTest(path=path), self.assertRaises(ValueError):
                build_mcp_sdk_asgi_app(capability_adapter=FakeAdapter(), path=path)

    def test_rejects_adapter_without_server_builder(self):
        with self.assertRaises(TypeError):
            build_mcp_sdk_asgi_app(capability_adapter=object(), path="/mcp/v1")

    def test_rejects_server_without_streamable_http_transport(self):
        with self.assertRaises(TypeError):
            build_mcp_sdk_asgi_app(
                capability_adapter=object(),
                path="/mcp/v1",
                server_factory=lambda _adapter: object(),
            )

    def test_rejects_transport_without_lifespan_context(self):
        server = SimpleNamespace(streamable_http_app=lambda **_kwargs: object())
        with self.assertRaises(TypeError):
            build_mcp_sdk_asgi_app(
                capability_adapter=object(),
                path="/mcp/v1",
                server_factory=lambda _adapter: server,
            )
