"""Provider-neutral, opt-in URL composition for first-party OAuth endpoints.

Authorization and token views are supplied by a separately reviewed provider
adapter (for example, DOT). This module never imports that provider, installs
apps, changes settings, or mounts these patterns into the project's URLconf.
The host must explicitly include the returned patterns behind its release gate.
"""
from __future__ import annotations

from collections.abc import Callable, Collection, Iterable, Mapping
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


def _endpoint_url(value: str, route: str, field: str, issuer: str) -> str:
    """Require an HTTPS endpoint on the issuer origin and exact registered path."""
    if not isinstance(value, str) or value != value.strip():
        raise ValueError(f"{field} must be an absolute HTTPS URL.")
    parsed = urlsplit(value)
    issuer_parts = urlsplit(issuer)
    try:
        port = parsed.port
        issuer_port = issuer_parts.port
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
        or parsed.scheme != issuer_parts.scheme
        or parsed.hostname.lower() != (issuer_parts.hostname or "").lower()
        or port != issuer_port
    ):
        raise ValueError(f"{field} must use the configured issuer HTTPS origin and match its registered route exactly.")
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
    """Build, but do not mount, OAuth URL patterns from trusted dependencies."""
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
            authorization_endpoint, routes["authorization"], "authorization_endpoint", issuer_config.issuer
        ),
        "token_endpoint": _endpoint_url(
            token_endpoint, routes["token"], "token_endpoint", issuer_config.issuer
        ),
        "jwks_uri": _endpoint_url(jwks_uri, routes["jwks"], "jwks_uri", issuer_config.issuer),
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


def build_guest_oauth_urlpatterns(
    *,
    issuer_config: IssuerConfig,
    registered_clients: Mapping[str, Collection[str]],
    rate_limit_check: Callable,
    authorization_endpoint: str,
    token_endpoint: str,
    jwks_uri: str,
    expected_resource: str | None = None,
    authorization_route: str = "oauth/authorize/",
    token_route: str = "oauth/token/",
    discovery_route: str = ".well-known/oauth-authorization-server",
    jwks_route: str = ".well-known/jwks.json",
    cookie_path: str = "/oauth/authorize/",
    cache_max_age: int = 300,
) -> list[URLPattern]:
    """Compose the first-party Guest authorize/token adapters and public metadata.

    This is a pure route factory: it does not include URL patterns in a URLconf,
    load signing keys, provision clients, or activate an endpoint. The caller
    must pass an IssuerConfig backed by the persisted signing-key adapter and
    an explicit rate limiter before including the returned patterns.
    """
    if not isinstance(issuer_config, IssuerConfig):
        raise TypeError("A validated first-party Guest IssuerConfig is required.")
    if not isinstance(registered_clients, Mapping) or not registered_clients:
        raise ValueError("An explicit non-empty Guest OAuth client registry is required.")
    if any(
        not isinstance(client_id, str)
        or not client_id
        or client_id != client_id.strip()
        or not isinstance(redirect_uris, Collection)
        or isinstance(redirect_uris, (str, bytes))
        or not redirect_uris
        for client_id, redirect_uris in registered_clients.items()
    ):
        raise ValueError("Every Guest OAuth client must have explicit registered redirect URIs.")
    if not callable(rate_limit_check):
        raise TypeError("An explicit Guest OAuth rate limiter is required.")
    resource = issuer_config.resource_audience if expected_resource is None else expected_resource
    if resource != issuer_config.resource_audience:
        raise ValueError("Guest OAuth expected resource must match the configured issuer audience.")

    from mcp_oauth_server.guest_http_views import (
        create_guest_authorization_view,
        create_guest_token_view,
    )

    authorization_view = create_guest_authorization_view(
        registered_clients=registered_clients,
        expected_resource=resource,
        rate_limit_check=rate_limit_check,
        cookie_path=cookie_path,
    )
    token_view = create_guest_token_view(
        registered_clients=registered_clients,
        issuer_config=issuer_config,
        rate_limit_check=rate_limit_check,
    )
    return build_oauth_urlpatterns(
        issuer_config=issuer_config,
        authorization_view=authorization_view,
        token_view=token_view,
        signing_keys_provider=lambda: (issuer_config.signing_key,),
        authorization_endpoint=authorization_endpoint,
        token_endpoint=token_endpoint,
        jwks_uri=jwks_uri,
        authorization_route=authorization_route,
        token_route=token_route,
        discovery_route=discovery_route,
        jwks_route=jwks_route,
        cache_max_age=cache_max_age,
    )
