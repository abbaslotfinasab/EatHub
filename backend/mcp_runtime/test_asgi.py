import asyncio
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest import TestCase

from django.core.exceptions import ImproperlyConfigured

from mcp_runtime.asgi import FeatureGatedMcpASGI, build_feature_gated_asgi
from mcp_runtime.config import McpRuntimeConfig


def runtime_config(*, enabled, path="/mcp/v1"):
    return McpRuntimeConfig(
        enabled=enabled,
        path=path,
        issuer="https://auth.example.test/o" if enabled else "",
        audience="https://mcp.example.test" if enabled else "",
        allowed_client_ids=frozenset({"registered-client"}) if enabled else frozenset(),
        disclosure_purpose="customer_menu_browsing" if enabled else "",
        rate_limit_redis_url="rediss://redis.example.test:6379/0" if enabled else "",
    )


class FakeAsgiApp:
    def __init__(self, name):
        self.name = name
        self.calls = []
        self.events = []
        self.router = SimpleNamespace(lifespan_context=self.lifespan_context)

    @asynccontextmanager
    async def lifespan_context(self, _app):
        self.events.append("startup")
        try:
            yield
        finally:
            self.events.append("shutdown")

    async def __call__(self, scope, receive, send):
        self.calls.append(scope)


class FeatureGatedMcpAsgiTests(TestCase):
    def test_disabled_mode_returns_original_django_app_without_factory_call(self):
        django = FakeAsgiApp("django")
        def forbidden_factory(_config):
            raise AssertionError("disabled mode must not construct MCP")
        result = build_feature_gated_asgi(
            django_app=django,
            runtime_config=runtime_config(enabled=False),
            mcp_app_factory=forbidden_factory,
        )
        self.assertIs(result, django)

    def test_enabled_mode_fails_closed_without_production_factory(self):
        with self.assertRaises(ImproperlyConfigured):
            build_feature_gated_asgi(
                django_app=FakeAsgiApp("django"),
                runtime_config=runtime_config(enabled=True),
            )

    def test_enabled_mode_fails_closed_if_factory_returns_none(self):
        with self.assertRaises(ImproperlyConfigured):
            build_feature_gated_asgi(
                django_app=FakeAsgiApp("django"),
                runtime_config=runtime_config(enabled=True),
                mcp_app_factory=lambda _config: None,
            )

    def test_http_routing_matches_only_exact_path_and_descendants(self):
        async def run():
            django = FakeAsgiApp("django")
            mcp = FakeAsgiApp("mcp")
            app = build_feature_gated_asgi(
                django_app=django,
                runtime_config=runtime_config(enabled=True),
                mcp_app_factory=lambda _config: mcp,
            )
            async def receive():
                return {"type": "http.request", "body": b"", "more_body": False}
            async def send(_message):
                pass

            for path in ("/mcp/v1", "/mcp/v1/tools"):
                await app({"type": "http", "path": path}, receive, send)
            for path in ("/mcp", "/mcp/v10", "/mcp/v1evil", "/api/menu"):
                await app({"type": "http", "path": path}, receive, send)
            await app({"type": "websocket", "path": "/mcp/v1"}, receive, send)

            self.assertEqual([x["path"] for x in mcp.calls], ["/mcp/v1", "/mcp/v1/tools"])
            self.assertEqual(
                [x["path"] for x in django.calls],
                ["/mcp", "/mcp/v10", "/mcp/v1evil", "/api/menu", "/mcp/v1"],
            )
        asyncio.run(run())

    def test_lifespan_enters_and_exits_mcp_exactly_once(self):
        async def run():
            django = FakeAsgiApp("django")
            mcp = FakeAsgiApp("mcp")
            app = FeatureGatedMcpASGI(django_app=django, mcp_app=mcp, path="/mcp/v1")
            incoming = iter([
                {"type": "lifespan.startup"},
                {"type": "lifespan.shutdown"},
            ])
            sent = []
            async def receive():
                return next(incoming)
            async def send(message):
                sent.append(message)

            await app({"type": "lifespan"}, receive, send)
            self.assertEqual(mcp.events, ["startup", "shutdown"])
            self.assertEqual(
                sent,
                [
                    {"type": "lifespan.startup.complete"},
                    {"type": "lifespan.shutdown.complete"},
                ],
            )
            self.assertEqual(django.calls, [])
        asyncio.run(run())

    def test_invalid_mcp_app_is_rejected(self):
        with self.assertRaises(TypeError):
            FeatureGatedMcpASGI(
                django_app=FakeAsgiApp("django"),
                mcp_app=object(),
                path="/mcp/v1",
            )

    def test_path_prefix_collision_is_rejected(self):
        with self.assertRaises(ValueError):
            FeatureGatedMcpASGI(
                django_app=FakeAsgiApp("django"),
                mcp_app=FakeAsgiApp("mcp"),
                path="/mcp//v1",
            )
