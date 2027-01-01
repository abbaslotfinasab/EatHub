"""Dependency-injected Guest OAuth HTTP adapters; deliberately not mounted.

The authorization page is same-origin and CSRF protected. The QR handoff is
accepted only in its POST body. The token endpoint redeems a distinct opaque
authorization code and never returns a table-session bearer or refresh token.
"""
from __future__ import annotations

from collections.abc import Callable, Collection, Mapping
from html import escape
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from django.core.exceptions import RequestDataTooBig
from django.db import transaction as db_transaction
from django.http import HttpRequest, HttpResponse, HttpResponseRedirect, JsonResponse
from django.middleware.csrf import get_token
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt, csrf_protect

from mcp_oauth_server.config import IssuerConfig
from mcp_oauth_server.guest_issuer import (
    GuestOAuthExchangeError,
    issue_guest_access_token_from_authorization_code,
)
from table_context.guest_oauth_transactions import (
    GuestOAuthTransactionError,
    create_guest_oauth_authorization_transaction,
)

_MAX_REQUEST_BYTES = 16 * 1024
_AUTH_QUERY_FIELDS = frozenset({
    "response_type", "client_id", "redirect_uri", "state",
    "code_challenge", "code_challenge_method", "scope", "resource",
})
_APPROVAL_FIELDS = frozenset({"transaction_id", "state", "handoff_code"})
_TOKEN_FIELDS = frozenset({"grant_type", "code", "client_id", "redirect_uri", "code_verifier"})


def _request_body_too_large(request: HttpRequest) -> bool:
    """Enforce the endpoint body cap even when Content-Length is absent or invalid."""
    try:
        declared_length = request.META.get("CONTENT_LENGTH")
        if declared_length not in (None, "") and int(declared_length) > _MAX_REQUEST_BYTES:
            return True
        return len(request.body) > _MAX_REQUEST_BYTES
    except (RequestDataTooBig, TypeError, ValueError):
        return True


def _rate_limit_allows(check: Callable, request: HttpRequest, action: str) -> bool:
    """Fail closed if the explicitly injected host rate limiter errors or blocks."""
    try:
        return check(request, action) is True
    except Exception:
        return False


def _rate_limited_response() -> HttpResponse:
    response = _no_store(HttpResponse("Request temporarily unavailable.", status=429))
    response["Retry-After"] = "60"
    return response


def _no_store(response: HttpResponse) -> HttpResponse:
    response["Cache-Control"] = "no-store"
    response["Pragma"] = "no-cache"
    response["Referrer-Policy"] = "no-referrer"
    response["X-Content-Type-Options"] = "nosniff"
    response["X-Frame-Options"] = "DENY"
    response["Content-Security-Policy"] = (
        "default-src 'none'; form-action 'self'; base-uri 'none'; frame-ancestors 'none'"
    )
    return response


def _single_values(data, *, allowed: frozenset[str], required: frozenset[str]) -> dict[str, str] | None:
    """Reject duplicate, unknown, missing, empty, and oversized form values."""
    if set(data.keys()) != set(data.keys()).intersection(allowed):
        return None
    values: dict[str, str] = {}
    for key in data.keys():
        items = data.getlist(key)
        if len(items) != 1 or not isinstance(items[0], str) or not items[0]:
            return None
        values[key] = items[0]
    if not required.issubset(values):
        return None
    if any(len(value) > 4096 for value in values.values()):
        return None
    return values


def _append_authorization_response(redirect_uri: str, *, code: str, state: str) -> str:
    parsed = urlsplit(redirect_uri)
    existing = parse_qsl(parsed.query, keep_blank_values=True, strict_parsing=False)
    if any(key in {"code", "state", "error"} for key, _value in existing):
        raise ValueError("Registered redirect URI contains a reserved OAuth response parameter.")
    query = parsed.query
    addition = urlencode({"code": code, "state": state})
    return urlunsplit((parsed.scheme, parsed.netloc, parsed.path, f"{query}&{addition}" if query else addition, ""))


def create_guest_authorization_view(
    *,
    registered_clients: Mapping[str, Collection[str]],
    expected_resource: str,
    rate_limit_check: Callable[[HttpRequest, str], bool],
    cookie_path: str = "/oauth/authorize/",
):
    """Create an isolated same-origin authorize/approval view from trusted inputs.

    rate_limit_check must use a trusted client-identity source and return
    literal True to allow a request. Do not trust unconfigured forwarding headers.
    """
    if (
        not isinstance(registered_clients, Mapping)
        or not registered_clients
        or not isinstance(expected_resource, str)
        or not expected_resource.startswith("https://")
        or not callable(rate_limit_check)
        or not isinstance(cookie_path, str)
        or not cookie_path.startswith("/")
        or "?" in cookie_path
        or "#" in cookie_path
    ):
        raise ValueError("Trusted Guest OAuth authorization dependencies are invalid.")

    @csrf_protect
    def protected_authorization_view(request: HttpRequest) -> HttpResponse:
        if request.method == "GET":
            if len(request.META.get("QUERY_STRING", "")) > _MAX_REQUEST_BYTES:
                return _no_store(HttpResponse("Authorization request unavailable.", status=400))
            values = _single_values(
                request.GET,
                allowed=_AUTH_QUERY_FIELDS,
                required=_AUTH_QUERY_FIELDS,
            )
            if values is None or values["response_type"] != "code":
                return _no_store(HttpResponse("Authorization request unavailable.", status=400))
            try:
                started = create_guest_oauth_authorization_transaction(
                    client_id=values["client_id"],
                    redirect_uri=values["redirect_uri"],
                    state=values["state"],
                    code_challenge=values["code_challenge"],
                    code_challenge_method=values["code_challenge_method"],
                    scope=values["scope"],
                    resource=values["resource"],
                    registered_clients=registered_clients,
                    expected_resource=expected_resource,
                )
            except GuestOAuthTransactionError:
                return _no_store(HttpResponse("Authorization request unavailable.", status=400))

            cookie_name = f"eathub_guest_oauth_binding_{started.transaction_id}"
            csrf = escape(get_token(request), quote=True)
            transaction_id = escape(str(started.transaction_id), quote=True)
            state = escape(values["state"], quote=True)
            body = (
                "<!doctype html><html lang=\"en\"><head><meta charset=\"utf-8\">"
                "<meta name=\"viewport\" content=\"width=device-width,initial-scale=1\">"
                "<title>Continue to EatHub</title></head><body>"
                "<main><h1>Continue to EatHub</h1>"
                "<p>Submit the QR handoff code to continue. It is sent only to EatHub.</p>"
                "<form method=\"post\" action=\"\">"
                f"<input type=\"hidden\" name=\"csrfmiddlewaretoken\" value=\"{csrf}\">"
                f"<input type=\"hidden\" name=\"transaction_id\" value=\"{transaction_id}\">"
                f"<input type=\"hidden\" name=\"state\" value=\"{state}\">"
                "<label>QR handoff code <input name=\"handoff_code\" "
                "autocomplete=\"off\" autocapitalize=\"none\" required maxlength=\"32\"></label>"
                "<button type=\"submit\">Continue</button></form></main></body></html>"
            )
            response = _no_store(HttpResponse(body, content_type="text/html; charset=utf-8"))
            response.set_cookie(
                cookie_name,
                started.browser_binding_secret,
                max_age=300,
                secure=True,
                httponly=True,
                samesite="Strict",
                path=cookie_path,
            )
            return response

        if request.method == "POST":
            if request.content_type != "application/x-www-form-urlencoded":
                return _no_store(HttpResponse("Authorization request unavailable.", status=400))
            values = _single_values(
                request.POST,
                allowed=_APPROVAL_FIELDS | frozenset({"csrfmiddlewaretoken"}),
                required=_APPROVAL_FIELDS,
            )
            if values is None or not values["transaction_id"].isascii() or not values["transaction_id"].isdigit():
                return _no_store(HttpResponse("Authorization request unavailable.", status=400))
            transaction_id = int(values["transaction_id"])
            if transaction_id <= 0:
                return _no_store(HttpResponse("Authorization request unavailable.", status=400))
            cookie_name = f"eathub_guest_oauth_binding_{transaction_id}"
            browser_secret = request.COOKIES.get(cookie_name)
            if not browser_secret:
                return _no_store(HttpResponse("Authorization request unavailable.", status=400))

            try:
                from table_context.models import GuestOAuthAuthorizationTransaction
                from table_context.services import (
                    bind_handoff_for_guest_oauth,
                    issue_guest_oauth_authorization_code,
                )

                with db_transaction.atomic():
                    transaction_record = GuestOAuthAuthorizationTransaction.objects.filter(
                        pk=transaction_id,
                        expires_at__gt=timezone.now(),
                        approved_at__isnull=True,
                        completed_at__isnull=True,
                    ).first()
                    if transaction_record is None:
                        raise GuestOAuthTransactionError("Unavailable")
                    bind_handoff_for_guest_oauth(
                        values["handoff_code"],
                        client_id=transaction_record.client_id,
                        redirect_uri=transaction_record.redirect_uri,
                        code_challenge=transaction_record.code_challenge,
                    )
                    code = issue_guest_oauth_authorization_code(
                        transaction_id,
                        values["handoff_code"],
                        raw_state=values["state"],
                        browser_binding_secret=browser_secret,
                    )
                    location = _append_authorization_response(
                        transaction_record.redirect_uri,
                        code=code,
                        state=values["state"],
                    )
            except Exception:
                return _no_store(HttpResponse("Authorization request unavailable.", status=400))

            response = _no_store(HttpResponseRedirect(location))
            response.delete_cookie(cookie_name, path=cookie_path, samesite="Strict")
            return response

        response = _no_store(HttpResponse("Method not allowed.", status=405))
        response["Allow"] = "GET, POST"
        return response

    def authorization_view(request: HttpRequest) -> HttpResponse:
        if request.method == "POST" and _request_body_too_large(request):
            return _no_store(HttpResponse("Authorization request unavailable.", status=400))
        if request.method in {"GET", "POST"} and not _rate_limit_allows(
            rate_limit_check, request, "guest_oauth_authorize" if request.method == "GET" else "guest_oauth_approve",
        ):
            return _rate_limited_response()
        return _no_store(protected_authorization_view(request))

    return authorization_view


def create_guest_token_view(
    *,
    registered_clients: Mapping[str, Collection[str]],
    issuer_config: IssuerConfig,
    rate_limit_check: Callable[[HttpRequest, str], bool],
):
    """Create a POST-only public-client token endpoint with explicit dependencies.

    rate_limit_check must use a trusted client-identity source and return
    literal True to allow a request. Do not trust unconfigured forwarding headers.
    """
    if (
        not isinstance(registered_clients, Mapping)
        or not registered_clients
        or not isinstance(issuer_config, IssuerConfig)
        or not callable(rate_limit_check)
    ):
        raise ValueError("Trusted Guest OAuth token dependencies are invalid.")
    allowed_client_ids = frozenset(registered_clients.keys())

    @csrf_exempt
    def token_view(request: HttpRequest) -> HttpResponse:
        if not _rate_limit_allows(rate_limit_check, request, "guest_oauth_token"):
            return _rate_limited_response()
        if request.method != "POST":
            response = _no_store(JsonResponse({"error": "invalid_request"}, status=405))
            response["Allow"] = "POST"
            return response
        if (
            request.content_type != "application/x-www-form-urlencoded"
            or _request_body_too_large(request)
        ):
            return _no_store(JsonResponse({"error": "invalid_request"}, status=400))
        values = _single_values(
            request.POST,
            allowed=_TOKEN_FIELDS,
            required=_TOKEN_FIELDS,
        )
        if values is None or values["grant_type"] != "authorization_code":
            return _no_store(JsonResponse({"error": "invalid_grant"}, status=400))
        try:
            token = issue_guest_access_token_from_authorization_code(
                values["code"],
                client_id=values["client_id"],
                allowed_client_ids=allowed_client_ids,
                redirect_uri=values["redirect_uri"],
                code_verifier=values["code_verifier"],
                issuer_config=issuer_config,
                signing_key_loader=lambda: issuer_config.signing_key,
            )
        except GuestOAuthExchangeError:
            return _no_store(JsonResponse({"error": "invalid_grant"}, status=400))
        return _no_store(JsonResponse({
            "access_token": token.access_token,
            "token_type": "Bearer",
            "expires_in": token.expires_in,
        }))

    return token_view
