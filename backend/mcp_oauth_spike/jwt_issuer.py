"""Request-context-bound RFC 9068 access-token issuance for the isolated DOT POC.

This module is deliberately not imported by production settings. It relies on
DOT's pinned validator extension seam so token creation and persistence remain
inside DOT's existing transaction and refresh-token lifecycle.
"""

from datetime import datetime, timezone
from urllib.parse import urlsplit
from uuid import uuid4

import jwt
from django.conf import settings
from oauth2_provider.oauth2_validators import OAuth2Validator
from oauthlib.oauth2.rfc6749.errors import FatalClientError


def _single_resource_audience(resource):
    """Return one validated resource indicator; reject absent or ambiguous aud."""
    if isinstance(resource, str):
        values = [resource]
    elif isinstance(resource, (list, tuple)):
        values = list(resource)
    else:
        values = []

    if len(values) != 1 or not isinstance(values[0], str):
        raise FatalClientError("Exactly one approved resource indicator is required.")

    value = values[0]
    parsed = urlsplit(value)
    if parsed.scheme != "https" or not parsed.netloc or parsed.username or parsed.password or parsed.fragment:
        raise FatalClientError("The approved resource indicator must be an HTTPS URI.")
    return value


def issue_member_access_token(token, request, *, now=None):
    """Sign an access JWT using only the validated OAuth request context."""
    user = getattr(request, "user", None)
    client = getattr(request, "client", None)
    if (
        user is None
        or not getattr(user, "is_authenticated", False)
        or not getattr(user, "is_active", False)
    ):
        raise FatalClientError("An active authenticated member is required.")
    if client is None or not getattr(client, "client_id", None):
        raise FatalClientError("An authenticated OAuth client is required.")

    issuer = getattr(settings, "MCP_OAUTH_JWT_ISSUER", "")
    private_key = getattr(settings, "MCP_OAUTH_JWT_PRIVATE_KEY", "")
    key_id = getattr(settings, "MCP_OAUTH_JWT_KEY_ID", "")
    algorithm = getattr(settings, "MCP_OAUTH_JWT_ALGORITHM", "RS256")
    if not issuer or not private_key or not key_id or algorithm != "RS256":
        raise FatalClientError("RFC 9068 signing configuration is unavailable.")

    parsed_issuer = urlsplit(issuer)
    if (
        parsed_issuer.scheme != "https"
        or not parsed_issuer.netloc
        or parsed_issuer.username
        or parsed_issuer.password
        or parsed_issuer.fragment
    ):
        raise FatalClientError("The configured issuer must be an HTTPS URL.")

    expires_in = token.get("expires_in")
    if isinstance(expires_in, bool) or not isinstance(expires_in, int) or not 1 <= expires_in <= 900:
        raise FatalClientError("Access-token lifetime must be between 1 and 900 seconds.")

    scope = token.get("scope")
    if not isinstance(scope, str):
        raise FatalClientError("The approved OAuth scope set is invalid.")

    issued_at = int((now or datetime.now(timezone.utc)).timestamp())
    claims = {
        "iss": issuer,
        "aud": _single_resource_audience(getattr(request, "resource", None)),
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
        return jwt.encode(
            claims,
            private_key,
            algorithm="RS256",
            headers={"typ": "at+jwt", "kid": key_id},
        )
    except (jwt.PyJWTError, TypeError, ValueError) as exc:
        raise FatalClientError("The configured access-token signing key is invalid.") from exc


class EatHubMemberJWTValidator(OAuth2Validator):
    """Keep DOT's transaction, checksum storage, refresh rotation and revocation."""

    def _save_bearer_token(self, token, request, *args, **kwargs):
        if getattr(request, "grant_type", None) not in {"authorization_code", "refresh_token"}:
            raise FatalClientError("Only member authorization-code and refresh grants are supported.")

        # DOT resolves/validates RFC 8707 resource indicators here. Never derive
        # the audience from an untrusted value after token issuance begins.
        self._check_and_set_request_resource(request)
        token["access_token"] = issue_member_access_token(token, request)
        return super()._save_bearer_token(token, request, *args, **kwargs)
