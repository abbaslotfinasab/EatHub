from __future__ import annotations

from django.conf import settings
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.utils import timezone
from urllib.parse import urlsplit

from mcp_oauth_server.models import OAuthClient, OAuthClientAuditEvent


class OAuthClientLifecycleError(ValidationError):
    """Raised when an OAuth client lifecycle transition is invalid."""


def _require_operator(actor):
    if not getattr(actor, "is_authenticated", False) or not actor.has_perm("mcp_oauth_server.manage_oauth_clients"):
        raise PermissionDenied("Only authenticated operators with the dedicated OAuth-client permission may manage clients.")


def _validate_policy(*, redirect_uris, resource_audiences, allowed_scopes):
    values = {
        "redirect_uris": redirect_uris,
        "resource_audiences": resource_audiences,
        "allowed_scopes": allowed_scopes,
    }
    for field, items in values.items():
        if not isinstance(items, (list, tuple)) or not items:
            raise OAuthClientLifecycleError({field: "At least one explicit value is required."})
        if any(not isinstance(item, str) or not item or item != item.strip() for item in items):
            raise OAuthClientLifecycleError({field: "Values must be non-empty strings."})
        if len(set(items)) != len(items):
            raise OAuthClientLifecycleError({field: "Duplicate values are not allowed."})
    for uri in redirect_uris:
        parsed = urlsplit(uri)
        if (
            parsed.scheme != "https" or not parsed.hostname or "*" in uri
            or parsed.username is not None or parsed.password is not None or parsed.fragment
        ):
            raise OAuthClientLifecycleError({"redirect_uris": "Only exact absolute HTTPS redirect URIs are accepted."})
        try:
            parsed.port
        except ValueError as exc:
            raise OAuthClientLifecycleError({"redirect_uris": "A redirect URI contains an invalid port."}) from exc
    for audience in resource_audiences:
        parsed = urlsplit(audience)
        if (
            parsed.scheme != "https" or not parsed.hostname or "*" in audience
            or parsed.username is not None or parsed.password is not None
            or parsed.query or parsed.fragment
        ):
            raise OAuthClientLifecycleError({"resource_audiences": "Only exact HTTPS resource audiences are accepted."})
        try:
            parsed.port
        except ValueError as exc:
            raise OAuthClientLifecycleError({"resource_audiences": "A resource audience contains an invalid port."}) from exc
    provider = getattr(settings, "OAUTH2_PROVIDER", {})
    known_scopes = provider.get("SCOPES", {}) if isinstance(provider, dict) else {}
    if not isinstance(known_scopes, dict) or not set(allowed_scopes).issubset(known_scopes):
        raise OAuthClientLifecycleError({"allowed_scopes": "Every scope must be explicitly defined by the issuer."})


def validate_dot_application_projection(client, *, application=None):
    """Fail closed when DOT's protocol record drifts from EatHub's client registry.

    DOT is a protocol projection, never an independent policy source. Validate
    the exact object being used at the current protocol boundary so a stale or
    mutated in-memory Application cannot authorize an unregistered redirect.
    """
    from oauth2_provider.models import Application

    application = application if application is not None else client.dot_application
    expected_redirects = "\n".join(client.redirect_uris)
    if (
        application.pk != client.dot_application_id
        or application.client_id != client.client_id
        or application.user_id != client.owner_id
        or application.client_type != Application.CLIENT_PUBLIC
        or application.authorization_grant_type != Application.GRANT_AUTHORIZATION_CODE
        or application.redirect_uris != expected_redirects
        or application.skip_authorization is not False
        or client.require_consent is not True
    ):
        raise OAuthClientLifecycleError(
            "The OAuth Toolkit Application projection does not match the authoritative EatHub client registry."
        )
    return application


@transaction.atomic
def provision_public_client(
    *,
    actor,
    owner,
    display_name,
    environment,
    redirect_uris,
    resource_audiences,
    allowed_scopes,
    business=None,
):
    """Create a pending public client and its DOT protocol projection atomically."""
    _require_operator(actor)
    if not getattr(owner, "is_active", False):
        raise OAuthClientLifecycleError("Client owner must be an active user.")
    if not display_name or len(display_name) > 160:
        raise OAuthClientLifecycleError("A display name of at most 160 characters is required.")
    if environment not in OAuthClient.Environment.values:
        raise OAuthClientLifecycleError("Unknown OAuth client environment.")
    _validate_policy(
        redirect_uris=redirect_uris,
        resource_audiences=resource_audiences,
        allowed_scopes=allowed_scopes,
    )

    from oauth2_provider.models import Application

    application = Application.objects.create(
        name=display_name,
        user=owner,
        client_type=Application.CLIENT_PUBLIC,
        authorization_grant_type=Application.GRANT_AUTHORIZATION_CODE,
        redirect_uris="\n".join(redirect_uris),
        skip_authorization=False,
    )
    client = OAuthClient.objects.create(
        client_id=application.client_id,
        display_name=display_name,
        owner=owner,
        business=business,
        environment=environment,
        status=OAuthClient.Status.PENDING,
        redirect_uris=list(redirect_uris),
        resource_audiences=list(resource_audiences),
        allowed_scopes=list(allowed_scopes),
        require_consent=True,
        dot_application=application,
        created_by=actor,
        updated_by=actor,
    )
    validate_dot_application_projection(client, application=application)
    OAuthClientAuditEvent.objects.create(
        client=client,
        actor=actor,
        action="provisioned",
        to_status=client.status,
        details={"environment": environment, "client_type": "public"},
    )
    return client


@transaction.atomic
def activate_client(*, actor, client_id):
    _require_operator(actor)
    client = OAuthClient.objects.select_for_update().select_related("dot_application").get(
        client_id=client_id
    )
    if client.status != OAuthClient.Status.PENDING:
        raise OAuthClientLifecycleError("Only pending clients can be activated.")
    _validate_policy(
        redirect_uris=client.redirect_uris,
        resource_audiences=client.resource_audiences,
        allowed_scopes=client.allowed_scopes,
    )
    validate_dot_application_projection(client)
    client.status = OAuthClient.Status.ACTIVE
    client.updated_by = actor
    client.version += 1
    client.full_clean()
    client.save(update_fields=["status", "updated_by", "version", "updated_at"])
    OAuthClientAuditEvent.objects.create(
        client=client, actor=actor, action="activated",
        from_status=OAuthClient.Status.PENDING, to_status=client.status,
    )
    return client


@transaction.atomic
def disable_client(*, actor, client_id, reason):
    _require_operator(actor)
    if not isinstance(reason, str) or not reason.strip() or len(reason) > 500:
        raise OAuthClientLifecycleError("A disable reason of 1–500 characters is required.")
    client = OAuthClient.objects.select_for_update().get(client_id=client_id)
    if client.status != OAuthClient.Status.ACTIVE:
        raise OAuthClientLifecycleError("Only active clients can be disabled.")
    # Registry state and both DOT credential families share this transaction.
    # DOT's refresh-token relation is not guaranteed to cascade from access-token
    # deletion, so revoke each model explicitly rather than relying on FK behavior.
    from oauth2_provider.models import get_access_token_model, get_refresh_token_model
    access_token_model = get_access_token_model()
    refresh_token_model = get_refresh_token_model()
    client.status = OAuthClient.Status.DISABLED
    client.disabled_reason = reason.strip()
    client.updated_by = actor
    client.version += 1
    client.save(update_fields=["status", "disabled_reason", "updated_by", "version", "updated_at"])
    refresh_token_model.objects.filter(application=client.dot_application).delete()
    access_token_model.objects.filter(application=client.dot_application).delete()
    OAuthClientAuditEvent.objects.create(
        client=client, actor=actor, action="disabled",
        from_status=OAuthClient.Status.ACTIVE, to_status=client.status,
        details={"reason": client.disabled_reason},
    )
    return client


@transaction.atomic
def retire_client(*, actor, client_id):
    _require_operator(actor)
    client = OAuthClient.objects.select_for_update().get(client_id=client_id)
    if client.status not in {OAuthClient.Status.PENDING, OAuthClient.Status.DISABLED}:
        raise OAuthClientLifecycleError("Only pending or disabled clients can be retired.")
    previous_status = client.status
    client.status = OAuthClient.Status.RETIRED
    client.retired_at = timezone.now()
    client.updated_by = actor
    client.version += 1
    client.save(update_fields=["status", "retired_at", "updated_by", "version", "updated_at"])
    OAuthClientAuditEvent.objects.create(
        client=client, actor=actor, action="retired",
        from_status=previous_status, to_status=client.status,
    )
    return client
