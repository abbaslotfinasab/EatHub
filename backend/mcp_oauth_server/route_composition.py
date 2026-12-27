"""Provider-neutral, opt-in URL composition for first-party OAuth endpoints.

Authorization and token views are supplied by a separately reviewed provider
adapter (for example, DOT). This module never imports that provider, installs
apps, changes settings, or mounts these patterns into the project's URLconf.
The host must explicitly include the returned patterns behind its release gate.
"""
from __future__ import annotations

from collections.abc import Callable, Iterable
from urllib.parse import urlsplit

from django.urls import URLPattern, path

from mcp_oauth_server.config import IssuerConfig
from mcp_oauth_server.views import create_discovery_view, create_jwks_view


def _route_path(value: str, field: str) -> str:
    """Validate a Django route string without converters or ambiguous paths."""
    if (
        not isinstance(value, str)
        or not value
        or value.startswith("/")
        or value.startswith("//")
        or "?" in value
        or "#" in value
        or "\\" in value
        or any(character.isspace() or ord(character) < 32 for character in value)
        or any(character in value for character in "<>{}")
        or "//" in value
    ):
        raise ValueError(f"{field} must be a normalized relative Django route.")
    segments = value.split("/")
    if any(segment in {".", ".."} for segment in segments):
        raise ValueError(f"{field} cannot contain dot segments.")
    return value


def _endpoint_url(value: str, route: str, field: str) -> str:
    """Require an HTTPS endpoint whose URL path exactly matches its route."""
    if not isinstance(value, str) or value != value.strip():
        raise ValueError(f"{field} must be an absolute HTTPS URL.")
    parsed = urlsplit(value)
    try:
        parsed.port
    except ValueError as exc:
        raise ValueError(f"{field} contains an invalid port.") from exc
    if (
        parsed.scheme != "https"
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
        or parsed.query
        or parsed.fragment
        or parsed.path != "/" + route
    ):
        raise ValueError(f"{field} must be HTTPS and match its registered route exactly.")
    return value


def build_oauth_urlpatterns(
    *,
    issuer_config: IssuerConfig,
    authorization_view: Callable,
    token_view: Callable,
    signing_keys_provider: Callable[[], Iterable],
    authorization_endpoint: str,
    token_endpoint: str,
    jwks_uri: str,
    authorization_route: str = "oauth/authorize/",
    token_route: str = "oauth/token/",
    discovery_route: str = ".well-known/oauth-authorization-server",
    jwks_route: str = ".well-known/jwks.json",
    cache_max_age: int = 300,
) -> list[URLPattern]:
    """Build, but do not mount, OAuth URL patterns from trusted dependencies.

    The provider-specific authorization/token views are injected as ordinary
    Django callables. Discovery and JWKS stay first-party and expose only the
    validated issuer metadata and public signing-key projection.
    """
    if not isinstance(issuer_config, IssuerConfig):
        raise TypeError("A validated first-party IssuerConfig is required.")
    for name, view in (
        ("authorization_view", authorization_view),
        ("token_view", token_view),
        ("signing_keys_provider", signing_keys_provider),
    ):
        if not callable(view):
            raise TypeError(f"{name} must be an explicit callable.")

    routes = {
        "authorization": _route_path(authorization_route, "authorization_route"),
        "token": _route_path(token_route, "token_route"),
        "discovery": _route_path(discovery_route, "discovery_route"),
        "jwks": _route_path(jwks_route, "jwks_route"),
    }
    if len(set(routes.values())) != len(routes):
        raise ValueError("OAuth endpoint routes must be unique.")

    endpoints = {
        "authorization_endpoint": _endpoint_url(
            authorization_endpoint, routes["authorization"], "authorization_endpoint"
        ),
        "token_endpoint": _endpoint_url(
            token_endpoint, routes["token"], "token_endpoint"
        ),
        "jwks_uri": _endpoint_url(jwks_uri, routes["jwks"], "jwks_uri"),
    }

    discovery_view = create_discovery_view(
        issuer_config,
        authorization_endpoint=endpoints["authorization_endpoint"],
        token_endpoint=endpoints["token_endpoint"],
        jwks_uri=endpoints["jwks_uri"],
        cache_max_age=cache_max_age,
    )
    jwks_view = create_jwks_view(signing_keys_provider, cache_max_age=cache_max_age)

    return [
        path(routes["authorization"], authorization_view, name="eathub-oauth-authorize"),
        path(routes["token"], token_view, name="eathub-oauth-token"),
        path(routes["discovery"], discovery_view, name="eathub-oauth-discovery"),
        path(routes["jwks"], jwks_view, name="eathub-oauth-jwks"),
    ]
