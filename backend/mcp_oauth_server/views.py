"""Unwired, dependency-injected HTTP views for OAuth discovery and JWKS.

Importing this module does not read Django settings or register routes. The host
application must explicitly construct these views and mount them behind its
feature gate after security review.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from typing import Any

from django.http import HttpRequest, JsonResponse
from django.views.decorators.cache import cache_control
from django.views.decorators.http import require_GET

from mcp_oauth_server.config import IssuerConfig
from mcp_oauth_server.metadata import (
    build_authorization_server_metadata,
    build_jwks_document,
)
from mcp_oauth_server.signing import SigningKey


SigningKeyProvider = Callable[[], Iterable[SigningKey]]


def _json_response(document: dict[str, Any], *, max_age: int) -> JsonResponse:
    response = JsonResponse(document, json_dumps_params={"separators": (",", ":")})
    response["X-Content-Type-Options"] = "nosniff"
    response["Cache-Control"] = f"public, max-age={max_age}, must-revalidate"
    return response


def create_discovery_view(
    config: IssuerConfig,
    *,
    authorization_endpoint: str,
    token_endpoint: str,
    jwks_uri: str,
    cache_max_age: int = 300,
):
    """Create a GET-only metadata view from validated, explicit issuer inputs."""
    if isinstance(cache_max_age, bool) or not isinstance(cache_max_age, int) or not 0 <= cache_max_age <= 3600:
        raise ValueError("Discovery cache lifetime must be an integer from 0 to 3600 seconds.")

    document = build_authorization_server_metadata(
        config,
        authorization_endpoint=authorization_endpoint,
        token_endpoint=token_endpoint,
        jwks_uri=jwks_uri,
    )

    @require_GET
    @cache_control(public=True, max_age=cache_max_age, must_revalidate=True)
    def discovery_view(request: HttpRequest) -> JsonResponse:
        return _json_response(document, max_age=cache_max_age)

    return discovery_view


def create_jwks_view(
    signing_keys_provider: SigningKeyProvider,
    *,
    cache_max_age: int = 300,
):
    """Create a GET-only public JWKS view; resolve the key set per request.

    A provider allows an application-owned rotation mechanism to publish the
    active and retiring public keys without changing this HTTP adapter.
    """
    if not callable(signing_keys_provider):
        raise ValueError("A callable trusted signing-key provider is required.")
    if isinstance(cache_max_age, bool) or not isinstance(cache_max_age, int) or not 0 <= cache_max_age <= 3600:
        raise ValueError("JWKS cache lifetime must be an integer from 0 to 3600 seconds.")

    @require_GET
    @cache_control(public=True, max_age=cache_max_age, must_revalidate=True)
    def jwks_view(request: HttpRequest) -> JsonResponse:
        document = build_jwks_document(signing_keys_provider())
        return _json_response(document, max_age=cache_max_age)

    return jwks_view
