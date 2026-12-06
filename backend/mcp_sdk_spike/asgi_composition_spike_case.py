"""Contract tests for the isolated MCP/Django ASGI composition harness."""
import asyncio
import unittest
from contextlib import asynccontextmanager
from types import SimpleNamespace

from mcp_sdk_spike.asgi_composition import McpDjangoASGI


class RecordingApp:
    def __init__(self, label):
        self.label = label
        self.calls = []

    async def __call__(self, scope, receive, send):
        self.calls.append(scope.get("path"))
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": self.label.encode()})


class LifecycleRouter:
    def __init__(self, events, fail_startup=False):
        self.events = events
        self.fail_startup = fail_startup

    @asynccontextmanager
    async def lifespan_context(self, app):
        self.events.append("startup")
        if self.fail_startup:
            raise RuntimeError("startup failed")
        try:
            yield
        finally:
            self.events.append("shutdown")


class McpApp(RecordingApp):
    def __init__(self, events, fail_startup=False):
        super().__init__("mcp")
        self.router = LifecycleRouter(events, fail_startup)


async def invoke_http(app, path):
    sent = []

    async def receive():
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(message):
        sent.append(message)

    await app({"type": "http", "path": path, "method": "GET", "headers": []}, receive, send)
    return sent


class McpDjangoASGITests(unittest.IsolatedAsyncioTestCase):
    async def test_routes_only_mcp_prefix_to_mcp_app(self):
        events = []
        django = RecordingApp("django")
        mcp = McpApp(events)
        app = McpDjangoASGI(django_app=django, mcp_app=mcp, mcp_path="/mcp/v1")

        mcp_response = await invoke_http(app, "/mcp/v1")
        nested_response = await invoke_http(app, "/mcp/v1/tools")
        django_response = await invoke_http(app, "/api/public/menu")
        prefix_collision_response = await invoke_http(app, "/mcp/v10")

        self.assertEqual(mcp_response[-1]["body"], b"mcp")
        self.assertEqual(nested_response[-1]["body"], b"mcp")
        self.assertEqual(django_response[-1]["body"], b"django")
        self.assertEqual(prefix_collision_response[-1]["body"], b"django")
        self.assertEqual(mcp.calls, ["/mcp/v1", "/mcp/v1/tools"])
        self.assertEqual(django.calls, ["/api/public/menu", "/mcp/v10"])

    async def test_lifespan_enters_and_exits_mcp_session_manager(self):
        events = []
        app = McpDjangoASGI(
            django_app=RecordingApp("django"),
            mcp_app=McpApp(events),
        )
        messages = asyncio.Queue()
        await messages.put({"type": "lifespan.startup"})
        await messages.put({"type": "lifespan.shutdown"})
        sent = []

        async def receive():
            return await messages.get()

        async def send(message):
            sent.append(message)

        await app({"type": "lifespan"}, receive, send)

        self.assertEqual(events, ["startup", "shutdown"])
        self.assertEqual(
            sent,
            [
                {"type": "lifespan.startup.complete"},
                {"type": "lifespan.shutdown.complete"},
            ],
        )

    async def test_startup_failure_fails_lifespan_closed(self):
        events = []
        app = McpDjangoASGI(
            django_app=RecordingApp("django"),
            mcp_app=McpApp(events, fail_startup=True),
        )
        messages = asyncio.Queue()
        await messages.put({"type": "lifespan.startup"})
        sent = []

        async def receive():
            return await messages.get()

        async def send(message):
            sent.append(message)

        await app({"type": "lifespan"}, receive, send)

        self.assertEqual(len(sent), 1)
        self.assertEqual(sent[0]["type"], "lifespan.startup.failed")
        self.assertEqual(events, ["startup"])

    async def test_rejects_root_mcp_path(self):
        with self.assertRaises(ValueError):
            McpDjangoASGI(
                django_app=RecordingApp("django"),
                mcp_app=McpApp([]),
                mcp_path="/",
            )


if __name__ == "__main__":
    unittest.main()
