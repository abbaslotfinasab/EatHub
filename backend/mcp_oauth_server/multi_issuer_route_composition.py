"""One-host, multi-issuer OAuth route composition for EatHub MCP.

The member and guest issuers keep separate issuer identities, keys, audiences,
client policies and adapters while sharing one Django/ASGI URL tree. This
factory only returns URLPattern objects; the host must explicitly mount them.
"""
from __future__ import annotations

from collections.abc import Callable, Collection, Iterable, Mapping
from urllib.parse import urlsplit

from django.urls import URLPattern

from mcp_oauth_server.config import IssuerConfig
from mcp_oauth_server.route_composition import (
    build_guest_oauth_urlpatterns,
    build_oauth_urlpatterns,
)


def _require_distinct_issuers(member: IssuerConfig, guest: IssuerConfig) -> None:
    if not isinstance(member, IssuerConfig) or not isinstance(guest, IssuerConfig):
        raise TypeError("Validated member and guest IssuerConfig values are required.")
    if member.issuer == guest.issuer:
        raise ValueError("Member and Guest OAuth issuer identities must be distinct.")
    if member.resource_audience != guest.resource_audience:
        raise ValueError("Member and Guest OAuth issuers must pin the same MCP resource audience.")


def build_eathub_multi_issuer_oauth_urlpatterns(
    *,
    member_issuer_config: IssuerConfig,
    member_authorization_view: Callable,
    member_token_view: Callable,
    member_signing_keys_provider: Callable[[], Iterable],
    guest_issuer_config: IssuerConfig,
    guest_registered_clients: Mapping[str, Collection[str]],
    guest_rate_limit_check: Callable,
    authorization_endpoint_origin: str,
) -> list[URLPattern]:
    """Compose Member and Guest OAuth endpoints under one host, without mounting.

    Route prefixes are deliberately disjoint. The caller supplies the member
    provider's authorization/token views and signing-key provider explicitly;
    Guest continues to use the first-party browser-bound adapters.
    """
    _require_distinct_issuers(member_issuer_config, guest_issuer_config)
    if not isinstance(authorization_endpoint_origin, str) or authorization_endpoint_origin != authorization_endpoint_origin.strip():
        raise TypeError("An explicit HTTPS authorization endpoint origin is required.")
    parsed_origin = urlsplit(authorization_endpoint_origin)
    try:
        port = parsed_origin.port
    except ValueError as exc:
        raise ValueError("The OAuth endpoint origin contains an invalid port.") from exc
    if (
        parsed_origin.scheme != "https"
        or not parsed_origin.hostname
        or parsed_origin.username is not None
        or parsed_origin.password is not None
        or parsed_origin.path not in ("", "/")
        or parsed_origin.query
        or parsed_origin.fragment
    ):
        raise ValueError("The OAuth endpoint origin must be an absolute HTTPS origin without a path.")
    origin = f"https://{parsed_origin.netloc}"

    member_prefix = "member"
    guest_prefix = "guest"
    member_patterns = build_oauth_urlpatterns(
        issuer_config=member_issuer_config,
        authorization_view=member_authorization_view,
        token_view=member_token_view,
        signing_keys_provider=member_signing_keys_provider,
        authorization_endpoint=f"{origin}/{member_prefix}/oauth/authorize/",
        token_endpoint=f"{origin}/{member_prefix}/oauth/token/",
        jwks_uri=f"{origin}/{member_prefix}/.well-known/jwks.json",
        authorization_route=f"{member_prefix}/oauth/authorize/",
        token_route=f"{member_prefix}/oauth/token/",
        discovery_route=f"{member_prefix}/.well-known/oauth-authorization-server",
        jwks_route=f"{member_prefix}/.well-known/jwks.json",
    )
    guest_patterns = build_guest_oauth_urlpatterns(
        issuer_config=guest_issuer_config,
        registered_clients=guest_registered_clients,
        rate_limit_check=guest_rate_limit_check,
        authorization_endpoint=f"{origin}/{guest_prefix}/oauth/authorize/",
        token_endpoint=f"{origin}/{guest_prefix}/oauth/token/",
        jwks_uri=f"{origin}/{guest_prefix}/.well-known/jwks.json",
        authorization_route=f"{guest_prefix}/oauth/authorize/",
        token_route=f"{guest_prefix}/oauth/token/",
        discovery_route=f"{guest_prefix}/.well-known/oauth-authorization-server",
        jwks_route=f"{guest_prefix}/.well-known/jwks.json",
        cookie_path=f"/{guest_prefix}/oauth/authorize/",
    )

    patterns = []
    for issuer_label, issuer_patterns in (
        (member_prefix, member_patterns),
        (guest_prefix, guest_patterns),
    ):
        for pattern in issuer_patterns:
            pattern.name = f"eathub-{issuer_label}-{pattern.name.removeprefix('eathub-oauth-')}"
            patterns.append(pattern)

    routes = [str(pattern.pattern) for pattern in patterns]
    names = [pattern.name for pattern in patterns]
    if len(set(routes)) != len(routes) or len(set(names)) != len(names):
        raise ValueError("Composed Member and Guest OAuth routes and names must be unique.")
    return patterns
