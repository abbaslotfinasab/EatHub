"""Explicit ASGI composition for the isolated MCP/Django lifecycle spike.

This module is a test harness, not imported by EatHub's production ASGI entrypoint.
It mounts an MCP ASGI app by path and explicitly enters its lifespan context,
which a plain Starlette Mount does not do for a mounted child application.
"""
from __future__ import annotations

from contextlib import AsyncExitStack
from typing import Any, Awaitable, Callable

ASGIApp = Callable[[dict[str, Any], Callable[..., Awaitable[dict[str, Any]]], Callable[..., Awaitable[None]]], Awaitable[None]]


class McpDjangoASGI:
    """Route MCP HTTP traffic while owning the MCP sub-app lifespan explicitly."""

    def __init__(self, *, django_app: ASGIApp, mcp_app: Any, mcp_path: str = "/mcp/v1"):
        normalized_path = "/" + mcp_path.strip("/")
        if normalized_path == "/":
            raise ValueError("MCP path must not be the root path.")
        if not hasattr(mcp_app, "router") or not hasattr(mcp_app.router, "lifespan_context"):
            raise TypeError("MCP app must expose a Starlette-compatible lifespan context.")
        self.django_app = django_app
        self.mcp_app = mcp_app
        self.mcp_path = normalized_path

    def _is_mcp_request(self, path: str) -> bool:
        return path == self.mcp_path or path.startswith(self.mcp_path + "/")

    async def __call__(self, scope, receive, send):
        scope_type = scope.get("type")
        if scope_type == "lifespan":
            await self._run_lifespan(scope, receive, send)
            return

        if scope_type == "http" and self._is_mcp_request(scope.get("path", "")):
            await self.mcp_app(scope, receive, send)
            return

        await self.django_app(scope, receive, send)

    async def _run_lifespan(self, scope, receive, send):
        async with AsyncExitStack() as stack:
            try:
                await stack.enter_async_context(
                    self.mcp_app.router.lifespan_context(self.mcp_app)
                )
            except Exception as exc:
                await send({"type": "lifespan.startup.failed", "message": "MCP application startup failed."})
                return

            await send({"type": "lifespan.startup.complete"})
            while True:
                message = await receive()
                if message["type"] == "lifespan.shutdown":
                    break

            await stack.aclose()
            await send({"type": "lifespan.shutdown.complete"})
