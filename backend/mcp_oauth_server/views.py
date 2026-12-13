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
from mcp_oauth_server.metadata import build_authorization_server_metadata, build_jwks_document
from mcp_oauth_server.signing import SigningKey

SigningKeyProvider = Callable[[], Iterable[SigningKey]]
_MAX_PUBLIC_CACHE_AGE = 300


def _validate_cache_age(cache_max_age: int) -> None:
    if isinstance(cache_max_age, bool) or not isinstance(cache_max_age, int) or not 0 <= cache_max_age <= _MAX_PUBLIC_CACHE_AGE:
        raise ValueError("Public OAuth metadata cache lifetime must be an integer from 0 to 300 seconds.")


def _json_response(document: dict[str, Any], *, max_age: int) -> JsonResponse:
    response = JsonResponse(document, json_dumps_params={"separators": (",", ":")})
    response["X-Content-Type-Options"] = "nosniff"
    response["Cache-Control"] = f"public, max-age={max_age}, must-revalidate"
    return response


def create_discovery_view(
    config: IssuerConfig, *, authorization_endpoint: str, token_endpoint: str,
    jwks_uri: str, cache_max_age: int = 300,
):
    """Create a GET-only metadata view from validated, explicit issuer inputs."""
    _validate_cache_age(cache_max_age)
    document = build_authorization_server_metadata(
        config, authorization_endpoint=authorization_endpoint,
        token_endpoint=token_endpoint, jwks_uri=jwks_uri,
    )

    @require_GET
    @cache_control(public=True, max_age=cache_max_age, must_revalidate=True)
    def discovery_view(request: HttpRequest) -> JsonResponse:
        return _json_response(document, max_age=cache_max_age)
    return discovery_view


def create_jwks_view(signing_keys_provider: SigningKeyProvider, *, cache_max_age: int = 300):
    """Create a GET-only public JWKS view; resolve the trusted provider per request."""
    if not callable(signing_keys_provider):
        raise ValueError("A callable trusted signing-key provider is required.")
    _validate_cache_age(cache_max_age)

    @require_GET
    @cache_control(public=True, max_age=cache_max_age, must_revalidate=True)
    def jwks_view(request: HttpRequest) -> JsonResponse:
        document = build_jwks_document(signing_keys_provider())
        return _json_response(document, max_age=cache_max_age)
    return jwks_view



def create_registry_jwks_view(public_jwks_provider: Callable[[], dict[str, list[dict[str, str]]]], *, cache_max_age: int = 300):
    """Create a GET-only JWKS view backed by the persisted public key ring."""
    if not callable(public_jwks_provider):
        raise ValueError("A callable trusted public-JWKS provider is required.")
    _validate_cache_age(cache_max_age)

    @require_GET
    @cache_control(public=True, max_age=cache_max_age, must_revalidate=True)
    def jwks_view(request: HttpRequest) -> JsonResponse:
        document = public_jwks_provider()
        if (
            not isinstance(document, dict)
            or set(document) != {"keys"}
            or not isinstance(document["keys"], list)
        ):
            raise ValueError("The managed public-JWKS provider returned an invalid document.")
        return _json_response(document, max_age=cache_max_age)
    return jwks_view
