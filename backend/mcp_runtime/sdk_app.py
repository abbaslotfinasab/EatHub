"""Build the official MCP SDK Streamable HTTP ASGI app from EatHub's adapter.

This is a dependency-injected transport composition primitive. It does not
create validators, OAuth issuers, runtime infrastructure, or mount a route.
"""
from __future__ import annotations

from collections.abc import Callable
from typing import Any


def build_mcp_sdk_asgi_app(
    *,
    capability_adapter: Any,
    path: str,
    server_factory: Callable[[Any], Any] | None = None,
) -> Any:
    """Create a Streamable HTTP app whose tool handlers are the canonical adapter."""
    if (
        not isinstance(path, str)
        or not path.startswith("/")
        or path == "/"
        or path.endswith("/")
        or "//" in path
        or "?" in path
        or "#" in path
        or any(ord(character) < 32 for character in path)
    ):
        raise ValueError("MCP transport path must be a normalized non-root absolute path.")

    if server_factory is None:
        build_server = getattr(capability_adapter, "build_server", None)
        if not callable(build_server):
            raise TypeError("Capability adapter must expose build_server().")
        server = build_server()
    else:
        server = server_factory(capability_adapter)

    streamable_http_app = getattr(server, "streamable_http_app", None)
    if not callable(streamable_http_app):
        raise TypeError("MCP SDK server must expose streamable_http_app().")

    app = streamable_http_app(streamable_http_path=path)
    router = getattr(app, "router", None)
    if router is None or not callable(getattr(router, "lifespan_context", None)):
        raise TypeError("MCP SDK ASGI app must expose a Starlette-compatible lifespan context.")
    return app
