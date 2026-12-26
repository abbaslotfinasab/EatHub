"""Fail-closed ASGI composition for the optional production MCP endpoint.

The disabled path returns the original Django ASGI callable unchanged. The
enabled path requires an explicitly constructed MCP application; this module
never imports the SDK, OAuth libraries, signing keys, or network clients.
"""
from __future__ import annotations

from contextlib import AsyncExitStack
from typing import Any, Awaitable, Callable

from django.core.exceptions import ImproperlyConfigured

from mcp_runtime.config import McpRuntimeConfig

ASGIApp = Callable[
    [dict[str, Any], Callable[..., Awaitable[dict[str, Any]]], Callable[..., Awaitable[None]]],
    Awaitable[None],
]


class FeatureGatedMcpASGI:
    """Route only the configured MCP HTTP path and own the child lifespan."""

    def __init__(self, *, django_app: ASGIApp, mcp_app: ASGIApp, path: str):
        if not isinstance(path, str) or not path.startswith("/") or path == "/" or path.endswith("/"):
            raise ValueError("MCP path must be a normalized non-root absolute path.")
        if "?" in path or "#" in path or "//" in path or any(ord(c) < 32 for c in path):
            raise ValueError("MCP path contains invalid characters.")
        router = getattr(mcp_app, "router", None)
        if router is None or not callable(getattr(router, "lifespan_context", None)):
            raise TypeError("MCP application must expose a Starlette-compatible lifespan context.")
        self.django_app = django_app
        self.mcp_app = mcp_app
        self.path = path

    def _matches(self, path: str) -> bool:
        return path == self.path or path.startswith(self.path + "/")

    async def __call__(self, scope, receive, send):
        scope_type = scope.get("type")
        if scope_type == "lifespan":
            await self._lifespan(receive, send)
            return
        if scope_type == "http" and self._matches(scope.get("path", "")):
            await self.mcp_app(scope, receive, send)
            return
        await self.django_app(scope, receive, send)

    async def _lifespan(self, receive, send):
        # ASGI servers send lifespan.startup before the application initializes.
        startup = await receive()
        if startup.get("type") != "lifespan.startup":
            raise RuntimeError("Expected ASGI lifespan.startup.")
        async with AsyncExitStack() as stack:
            try:
                await stack.enter_async_context(
                    self.mcp_app.router.lifespan_context(self.mcp_app)
                )
            except Exception:
                await send({
                    "type": "lifespan.startup.failed",
                    "message": "MCP application startup failed.",
                })
                return

            await send({"type": "lifespan.startup.complete"})
            shutdown = await receive()
            if shutdown.get("type") != "lifespan.shutdown":
                raise RuntimeError("Expected ASGI lifespan.shutdown.")
            await stack.aclose()
            await send({"type": "lifespan.shutdown.complete"})


def build_feature_gated_asgi(
    *,
    django_app: ASGIApp,
    runtime_config: McpRuntimeConfig,
    mcp_app_factory: Callable[[McpRuntimeConfig], ASGIApp] | None = None,
) -> ASGIApp:
    """Return Django unchanged when disabled; fail startup if enabled but incomplete.

    The factory is deliberately mandatory in enabled mode. It must return the
    fully authenticated, Dispatcher-backed MCP SDK ASGI application assembled
    by the production composition root. No default or probe server is provided.
    """
    if not runtime_config.enabled:
        return django_app
    if mcp_app_factory is None:
        raise ImproperlyConfigured(
            "EATHUB_MCP_ENABLED is true, but the production MCP composition factory is not installed."
        )
    mcp_app = mcp_app_factory(runtime_config)
    if mcp_app is None:
        raise ImproperlyConfigured("The production MCP composition factory returned no ASGI application.")
    try:
        return FeatureGatedMcpASGI(
            django_app=django_app,
            mcp_app=mcp_app,
            path=runtime_config.path,
        )
    except (TypeError, ValueError) as exc:
        raise ImproperlyConfigured("The production MCP ASGI application is invalid.") from exc
