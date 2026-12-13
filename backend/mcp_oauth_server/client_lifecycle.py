from __future__ import annotations

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.utils import timezone
from oauth2_provider.models import Application

from mcp_oauth_server.models import OAuthClient, OAuthClientAuditEvent


class OAuthClientLifecycleError(ValidationError):
    """Raised when an OAuth client lifecycle transition is invalid."""


def _require_operator(actor):
    if not getattr(actor, "is_authenticated", False) or not getattr(actor, "is_staff", False):
        raise PermissionDenied("Only authenticated staff may manage OAuth clients.")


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
        if not uri.startswith("https://") or "*" in uri:
            raise OAuthClientLifecycleError({"redirect_uris": "Only exact HTTPS redirect URIs are accepted."})
    for audience in resource_audiences:
        if not audience.startswith("https://") or "*" in audience:
            raise OAuthClientLifecycleError({"resource_audiences": "Only exact HTTPS audiences are accepted."})
    for scope in allowed_scopes:
        if scope.startswith("*"):
            raise OAuthClientLifecycleError({"allowed_scopes": "Wildcard scopes are forbidden."})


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
    if client.dot_application.client_type != Application.CLIENT_PUBLIC:
        raise OAuthClientLifecycleError("Only public OAuth clients are supported.")
    if client.dot_application.authorization_grant_type != Application.GRANT_AUTHORIZATION_CODE:
        raise OAuthClientLifecycleError("Only authorization-code grants are supported.")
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
    client.status = OAuthClient.Status.DISABLED
    client.disabled_reason = reason.strip()
    client.updated_by = actor
    client.version += 1
    client.save(update_fields=["status", "disabled_reason", "updated_by", "version", "updated_at"])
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
    client.status = OAuthClient.Status.RETIRED
    client.retired_at = timezone.now()
    client.updated_by = actor
    client.version += 1
    client.save(update_fields=["status", "retired_at", "updated_by", "version", "updated_at"])
    OAuthClientAuditEvent.objects.create(
        client=client, actor=actor, action="retired",
        from_status=OAuthClient.Status.DISABLED, to_status=client.status,
    )
    return client
