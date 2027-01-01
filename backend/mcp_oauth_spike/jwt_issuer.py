"""Request-context-bound RFC 9068 access-token issuance for the isolated DOT POC.

DOT remains responsible for authorization-code validation, transactions,
checksum-only persistence, refresh rotation, and revocation. Signing is routed
through the shared first-party issuer's strict claim-validation boundary.
This module is deliberately not imported by production settings.
"""
from collections.abc import Mapping
from datetime import datetime, timezone
from urllib.parse import urlsplit
from uuid import uuid4

from django.conf import settings
from oauth2_provider.oauth2_validators import OAuth2Validator
from oauthlib.oauth2.rfc6749.errors import FatalClientError

from mcp_oauth_server.config import IssuerConfigurationError, load_persisted_issuer_config
from mcp_oauth_server.signing import (
    SigningConfigurationError,
    build_jwks,
    sign_access_token,
)
from mcp_oauth_server.persisted_keys import (
    load_active_signing_key_from_store,
    load_published_public_signing_keys_from_store,
)


# This issuer is intentionally member-only. Each write scope is capability-
# specific and still requires explicit per-client provisioning; generic write
# and guest scopes remain forbidden.
MEMBER_ALLOWED_SCOPES = frozenset({
    "eathub:mcp:read",
    "business:create",
    "business:profile:update",
    "employees:deactivate",
})


def _https_uri(value, label):
    if not isinstance(value, str) or not value or value != value.strip():
        raise FatalClientError(f"The {label} must be an absolute HTTPS URI.")
    parsed = urlsplit(value)
    if (
        parsed.scheme != "https" or not parsed.hostname
        or parsed.username is not None or parsed.password is not None
        or parsed.query or parsed.fragment
    ):
        raise FatalClientError(f"The {label} must be HTTPS without credentials, query, or fragment.")
    try:
        parsed.port
    except ValueError as exc:
        raise FatalClientError(f"The {label} contains an invalid port.") from exc
    return value


def _single_resource_audience(resource):
    """Return one validated resource indicator; reject absent or ambiguous aud."""
    if isinstance(resource, str):
        values = [resource]
    elif isinstance(resource, (list, tuple)):
        values = list(resource)
    else:
        values = []
    if len(values) != 1:
        raise FatalClientError("Exactly one approved resource indicator is required.")
    return _https_uri(values[0], "resource indicator")


def issue_member_access_token(token, request, *, now=None):
    """Sign using only the authenticated user, validated client, and DOT resource."""
    user = getattr(request, "user", None)
    client = getattr(request, "client", None)
    if user is None or not getattr(user, "is_authenticated", False) or not getattr(user, "is_active", False):
        raise FatalClientError("An active authenticated member is required.")
    if client is None or not isinstance(getattr(client, "client_id", None), str) or not client.client_id:
        raise FatalClientError("An authenticated OAuth client is required.")

    enabled_clients = getattr(settings, "MCP_OAUTH_CLIENT_ENABLED", None)
    if not isinstance(enabled_clients, dict) or enabled_clients.get(client.client_id) is not True:
        raise FatalClientError("The OAuth client is not enabled for EatHub MCP.")

    issuer = _https_uri(getattr(settings, "MCP_OAUTH_JWT_ISSUER", ""), "issuer")
    key_id = getattr(settings, "MCP_OAUTH_JWT_KEY_ID", "")
    if (
        getattr(settings, "MCP_OAUTH_PERSISTED_SIGNING_ENABLED", False) is not True
        or not isinstance(key_id, str)
        or not key_id.strip()
    ):
        raise FatalClientError("Persisted RFC 9068 signing is disabled or unavailable.")

    expires_in = token.get("expires_in")
    if isinstance(expires_in, bool) or not isinstance(expires_in, int) or not 1 <= expires_in <= 900:
        raise FatalClientError("Access-token lifetime must be between 1 and 900 seconds.")
    scope = token.get("scope")
    if (
        not isinstance(scope, str)
        or len(scope.split()) != 1
        or scope not in MEMBER_ALLOWED_SCOPES
    ):
        raise FatalClientError("The requested member OAuth scope is not permitted.")

    # Re-check the current client policy at signing time, including refresh.
    # A scope removed from a client must not survive merely because an older
    # refresh token still carries it.
    from mcp_oauth_spike.scopes import EatHubClientScopes
    currently_allowed_scopes = frozenset(
        EatHubClientScopes().get_available_scopes(application=client, request=request)
    )
    if scope not in currently_allowed_scopes:
        raise FatalClientError("The OAuth client is not currently provisioned for this scope.")

    audience = _single_resource_audience(getattr(request, "resource", None))
    configured_audience = _https_uri(
        getattr(settings, "MCP_OAUTH_JWT_RESOURCE_AUDIENCE", ""),
        "configured resource audience",
    )
    if audience != configured_audience:
        raise FatalClientError("The requested resource is not an approved EatHub audience.")
    oauth2_provider_settings = getattr(settings, "OAUTH2_PROVIDER", {})
    configured_lifetime = (
        oauth2_provider_settings.get("ACCESS_TOKEN_EXPIRE_SECONDS", 900)
        if isinstance(oauth2_provider_settings, Mapping)
        else 900
    )
    try:
        issuer_config = load_persisted_issuer_config(
            {
                "MCP_OAUTH_ISSUER": issuer,
                "MCP_OAUTH_RESOURCE_AUDIENCE": configured_audience,
                "MCP_OAUTH_ACCESS_TOKEN_TTL_SECONDS": configured_lifetime,
                "MCP_OAUTH_SIGNING_KEY_ID": key_id,
            },
            key_loader=load_active_signing_key_from_store,
        )
    except IssuerConfigurationError as exc:
        raise FatalClientError("The configured persisted OAuth issuer is unavailable.") from exc
    if expires_in > issuer_config.access_token_lifetime_seconds:
        raise FatalClientError("Access-token lifetime exceeds the configured issuer maximum.")

    issued_at = int((now or datetime.now(timezone.utc)).timestamp())
    claims = {
        "iss": issuer_config.issuer,
        "aud": issuer_config.resource_audience,
        "sub": str(user.pk),
        "client_id": client.client_id,
        "principal_kind": "restaurant_member",
        "iat": issued_at,
        "exp": issued_at + expires_in,
        "jti": str(uuid4()),
        "scope": scope,
        "token_use": "access",
    }
    try:
        return sign_access_token(
            claims,
            issuer_config.signing_key,
            issuer=issuer_config.issuer,
            resource_audience=issuer_config.resource_audience,
            max_lifetime_seconds=issuer_config.access_token_lifetime_seconds,
            now=issued_at,
        )
    except SigningConfigurationError as exc:
        raise FatalClientError("The configured access-token signing policy rejected issuance.") from exc



def published_member_jwks():
    """Build the public-only JWKS document from persisted active/verify-only keys.

    This callable is intentionally not mounted as a URL by the isolated spike.
    A future reviewed composition root may expose it after root-keyring setup.
    """
    if getattr(settings, "MCP_OAUTH_PERSISTED_SIGNING_ENABLED", False) is not True:
        raise SigningConfigurationError("Persisted OAuth signing is disabled.")
    return build_jwks(load_published_public_signing_keys_from_store())


class EatHubMemberJWTValidator(OAuth2Validator):
    """Keep DOT's transaction, checksum storage, refresh rotation and revocation."""

    def validate_refresh_token(self, refresh_token, client, request, *args, **kwargs):
        # Let DOT verify token ownership first so a disabled client cannot
        # invalidate another client's refresh credential.
        valid = super().validate_refresh_token(
            refresh_token, client, request, *args, **kwargs
        )
        enabled_clients = getattr(settings, "MCP_OAUTH_CLIENT_ENABLED", None)
        enabled = (
            isinstance(enabled_clients, dict)
            and isinstance(getattr(client, "client_id", None), str)
            and enabled_clients.get(client.client_id) is True
        )
        if not valid or enabled:
            return valid

        # Disabling a client is a revocation event, not merely a temporary
        # issuance pause. Revoke its complete refresh family and bound access
        # tokens so re-enabling it cannot resurrect old credentials.
        refresh_instance = getattr(request, "refresh_token_instance", None)
        if refresh_instance is not None and refresh_instance.token_family:
            refresh_instance.revoke_family(refresh_instance.token_family)
        elif refresh_instance is not None:
            refresh_instance.revoke()
        return False

    def _save_bearer_token(self, token, request, *args, **kwargs):
        if getattr(request, "grant_type", None) not in {"authorization_code", "refresh_token"}:
            raise FatalClientError("Only member authorization-code and refresh grants are supported.")
        # DOT resolves and validates RFC 8707 resource indicators here. Never
        # derive the audience from an untrusted token-request field afterward.
        self._check_and_set_request_resource(request)
        token["access_token"] = issue_member_access_token(token, request)
        return super()._save_bearer_token(token, request, *args, **kwargs)
