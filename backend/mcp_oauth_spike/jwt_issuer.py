"""Request-context-bound RFC 9068 access-token issuance for the isolated DOT POC.

DOT remains responsible for authorization-code validation, transactions,
checksum-only persistence, refresh rotation, and revocation. Signing is routed
through the shared first-party issuer's strict claim-validation boundary.
This module is deliberately not imported by production settings.
"""
from datetime import datetime, timezone
from urllib.parse import urlsplit
from uuid import uuid4

from django.conf import settings
from oauth2_provider.oauth2_validators import OAuth2Validator
from oauthlib.oauth2.rfc6749.errors import FatalClientError

from mcp_oauth_server.signing import (
    SigningConfigurationError,
    load_active_signing_key,
    sign_access_token,
)


MEMBER_ALLOWED_SCOPES = frozenset({"eathub:mcp:read"})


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

    registered_client = None
    try:
        from mcp_oauth_server.models import OAuthClient
        from mcp_oauth_server.client_lifecycle import (
            OAuthClientLifecycleError,
            validate_dot_application_projection,
        )
        registered_client = OAuthClient.objects.select_related("dot_application").filter(
            client_id=client.client_id
        ).first()
        if registered_client is not None:
            if registered_client.status != OAuthClient.Status.ACTIVE:
                raise FatalClientError("The OAuth client is not active in the EatHub registry.")
            try:
                validate_dot_application_projection(registered_client, application=client)
            except (OAuthClientLifecycleError, AttributeError, TypeError, ValueError) as exc:
                raise FatalClientError("The OAuth Toolkit client projection does not match EatHub policy.") from exc
    except ImportError as exc:
        raise FatalClientError("The EatHub OAuth client registry is unavailable.") from exc

    if registered_client is None:
        # Compatibility path is opt-in for isolated legacy protocol fixtures.
        if getattr(settings, "MCP_OAUTH_ALLOW_LEGACY_SETTINGS_CLIENTS", False) is not True:
            raise FatalClientError("The OAuth client is not registered in EatHub.")
        enabled_clients = getattr(settings, "MCP_OAUTH_CLIENT_ENABLED", None)
        if not isinstance(enabled_clients, dict) or enabled_clients.get(client.client_id) is not True:
            raise FatalClientError("The OAuth client is not enabled for EatHub MCP.")

    issuer = _https_uri(getattr(settings, "MCP_OAUTH_JWT_ISSUER", ""), "issuer")
    signing_key = None
    try:
        from django.db import connection
        from mcp_oauth_server.models import OAuthSigningKey
        if OAuthSigningKey.objects.exists():
            if not connection.in_atomic_block:
                raise FatalClientError("Registry-backed signing requires an atomic token transaction.")
            from mcp_oauth_server.signing_key_encryption import acquire_signing_key_ring_shared_lock
            acquire_signing_key_ring_shared_lock()
            active_key = OAuthSigningKey.objects.select_for_update().filter(
                status=OAuthSigningKey.Status.ACTIVE
            ).first()
            if active_key is None:
                raise FatalClientError("The managed OAuth signing-key ring is unavailable.")
            from mcp_oauth_server.signing_key_encryption import decrypt_private_key
            private_material = decrypt_private_key(
                encrypted_private_key=active_key.encrypted_private_key,
                key_id=active_key.key_id,
                algorithm=active_key.algorithm,
                version=active_key.encryption_key_version,
                root_key_version=active_key.root_key_version,
            )
            signing_key = load_active_signing_key(
                private_key_pem=private_material,
                key_id=active_key.key_id,
                algorithm=active_key.algorithm,
            )
            if signing_key.public_jwk != active_key.public_jwk:
                raise FatalClientError("The active signing key does not match its registered public key.")
    except FatalClientError:
        raise
    except Exception as exc:
        raise FatalClientError("Managed OAuth signing-key resolution failed.") from exc

    if signing_key is None:
        if getattr(settings, "MCP_OAUTH_ALLOW_LEGACY_STATIC_SIGNING_KEY", False) is not True:
            raise FatalClientError("Registry-backed OAuth signing keys are required.")
        private_key = getattr(settings, "MCP_OAUTH_JWT_PRIVATE_KEY", "")
        key_id = getattr(settings, "MCP_OAUTH_JWT_KEY_ID", "")
        algorithm = getattr(settings, "MCP_OAUTH_JWT_ALGORITHM", "RS256")
        if not private_key or not key_id or algorithm != "RS256":
            raise FatalClientError("RFC 9068 signing configuration is unavailable.")

    expires_in = token.get("expires_in")
    if isinstance(expires_in, bool) or not isinstance(expires_in, int) or not 1 <= expires_in <= 900:
        raise FatalClientError("Access-token lifetime must be between 1 and 900 seconds.")
    scope = token.get("scope")
    if (
        not isinstance(scope, str)
        or len(scope.split()) != 1
        or frozenset(scope.split()) != MEMBER_ALLOWED_SCOPES
    ):
        raise FatalClientError("The approved OAuth scope set is not permitted for a member.")

    from mcp_oauth_spike.scopes import EatHubClientScopes
    currently_allowed_scopes = frozenset(
        EatHubClientScopes().get_available_scopes(application=client, request=request)
    )
    if scope not in currently_allowed_scopes:
        raise FatalClientError("The OAuth client is not currently provisioned for this scope.")
    if registered_client is not None and scope not in registered_client.allowed_scopes:
        raise FatalClientError("The requested scope is not in the current EatHub client policy.")

    audience = _single_resource_audience(getattr(request, "resource", None))
    configured_audience = _https_uri(
        getattr(settings, "MCP_OAUTH_JWT_RESOURCE_AUDIENCE", ""),
        "configured resource audience",
    )
    if audience != configured_audience:
        raise FatalClientError("The requested resource is not an approved EatHub audience.")
    if registered_client is not None and audience not in registered_client.resource_audiences:
        raise FatalClientError("The requested resource is not registered for this OAuth client.")
    issued_at = int((now or datetime.now(timezone.utc)).timestamp())
    claims = {
        "iss": issuer,
        "aud": audience,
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
        if signing_key is None:
            signing_key = load_active_signing_key(
                private_key_pem=private_key, key_id=key_id, algorithm=algorithm,
            )
        return sign_access_token(
            claims, signing_key, issuer=issuer, resource_audience=audience,
            max_lifetime_seconds=900, now=issued_at,
        )
    except SigningConfigurationError as exc:
        raise FatalClientError("The configured access-token signing policy rejected issuance.") from exc


class EatHubMemberJWTValidator(OAuth2Validator):
    """Keep DOT's transaction, checksum storage, refresh rotation and revocation."""

    def validate_refresh_token(self, refresh_token, client, request, *args, **kwargs):
        # Let DOT verify token ownership first so a disabled client cannot
        # invalidate another client's refresh credential.
        valid = super().validate_refresh_token(
            refresh_token, client, request, *args, **kwargs
        )
        try:
            from mcp_oauth_server.models import OAuthClient
            from mcp_oauth_server.client_lifecycle import (
                OAuthClientLifecycleError,
                validate_dot_application_projection,
            )
            # Serialize refresh validation with client disablement. DOT invokes
            # this validator inside its token-endpoint transaction; holding this
            # row lock through token rotation/signing means either refresh commits
            # first (then disablement deletes the newly issued credentials), or
            # disablement commits first (then refresh observes DISABLED and fails).
            registered = OAuthClient.objects.select_for_update().select_related(
                "dot_application"
            ).filter(client_id=client.client_id).first()
        except (ImportError, RuntimeError):
            # The registry is mandatory for refresh authorization. A lookup
            # failure must not activate the settings-only compatibility path.
            return False
        if registered is not None:
            try:
                validate_dot_application_projection(registered, application=client)
                enabled = registered.status == OAuthClient.Status.ACTIVE
            except (OAuthClientLifecycleError, AttributeError, TypeError, ValueError):
                enabled = False
        else:
            legacy_fallback = (
                getattr(settings, "MCP_OAUTH_ALLOW_LEGACY_SETTINGS_CLIENTS", False) is True
            )
            enabled_clients = getattr(settings, "MCP_OAUTH_CLIENT_ENABLED", None)
            enabled = (
                legacy_fallback
                and isinstance(enabled_clients, dict)
                and isinstance(getattr(client, "client_id", None), str)
                and enabled_clients.get(client.client_id) is True
            )
        if not valid or enabled:
            return valid
        # Drift or disablement is a revocation event, not merely a temporary
        # issuance pause. Revoke the complete refresh family so a later repair
        # of the projection cannot resurrect credentials issued under stale policy.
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
