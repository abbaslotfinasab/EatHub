"""Canonical MCP capabilities for EatHub's in-app invitation lifecycle.

All state transitions delegate to accounts.application.InvitationLifecycle.
The account inbox is tenantless but recipient-bound; create/revoke remain
tenant-scoped and require the employees.create permission plus Owner enforcement
inside the application service.
"""
from __future__ import annotations

from datetime import datetime
from typing import Any, Mapping

from accounts.application.invitation_lifecycle import (
    InvitationAccessDenied,
    InvitationConflict,
    InvitationLifecycle,
    InvitationUnavailable,
)
from capabilities.registry import CapabilityDefinition, CapabilityRegistry
from mcp_sdk_spike.token_validation_contract import OAuthScopePolicy, OAuthScopeRequirement

from capabilities.types import (
    ActorType,
    Availability,
    CapabilityError,
    Effect,
    IdempotencyMode,
    Risk,
    TenantMode,
)

VERSION = "1.0.0"
DISCLOSURE_PURPOSE = "account_access_management"

_EMPTY_INPUT = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "type": "object",
    "additionalProperties": False,
    "properties": {},
}
_ID_INPUT = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "type": "object",
    "additionalProperties": False,
    "required": ["invitation_id"],
    "properties": {"invitation_id": {"type": "integer", "minimum": 1}},
}
_CREATE_INPUT = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "type": "object",
    "additionalProperties": False,
    "required": ["email", "invite_role_id"],
    "properties": {
        "email": {"type": "string", "format": "email", "maxLength": 254},
        "invite_role_id": {"type": "integer", "minimum": 1},
    },
}
_REVOKE_INPUT = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "type": "object",
    "additionalProperties": False,
    "required": ["invitation_id"],
    "properties": {
        "invitation_id": {"type": "integer", "minimum": 1},
        "reason": {"type": "string", "maxLength": 2000},
    },
}


def _object_schema(properties: Mapping[str, Any], required: tuple[str, ...]) -> dict[str, Any]:
    return {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "type": "object",
        "additionalProperties": False,
        "required": list(required),
        "properties": dict(properties),
    }


def _output_schema(properties: Mapping[str, Any], required: tuple[str, ...]) -> dict[str, Any]:
    return _object_schema(properties, required)


def _actor_id(context) -> int:
    value = context.actor.actor_id
    if not isinstance(value, str) or not value.isdecimal() or int(value) < 1:
        raise CapabilityError("AUTHENTICATION_REQUIRED", "The authenticated account is unavailable.")
    return int(value)


def _business_id(context) -> int:
    value = context.tenant.business_id
    if not isinstance(value, str) or not value.isdecimal() or int(value) < 1:
        raise CapabilityError("TENANT_CONTEXT_INVALID", "A verified business context is required.")
    return int(value)


def _raise_domain_error(error: Exception) -> None:
    if isinstance(error, InvitationAccessDenied):
        raise CapabilityError("PERMISSION_DENIED", "The invitation operation is not authorized.") from error
    if isinstance(error, InvitationUnavailable):
        raise CapabilityError("INVITATION_UNAVAILABLE", "The invitation is unavailable.") from error
    if isinstance(error, InvitationConflict):
        raise CapabilityError("INVITATION_CONFLICT", str(error)) from error
    raise CapabilityError("INTERNAL_ERROR", "The invitation operation could not be completed.", retryable=True) from error


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value is not None else None


def build_invitation_capability_registry(*, lifecycle: InvitationLifecycle | None = None) -> CapabilityRegistry:
    service = lifecycle or InvitationLifecycle()
    registry = CapabilityRegistry()

    def register(
        capability_id: str,
        summary: str,
        description: str,
        input_schema: Mapping[str, Any],
        output_schema: Mapping[str, Any],
        handler,
        *,
        tenant_mode: TenantMode,
        effect: Effect,
        required_scopes: frozenset[str] = frozenset(),
    ) -> None:
        registry.register(CapabilityDefinition(
            capability_id=capability_id,
            version=VERSION,
            summary=summary,
            description=description,
            input_schema=input_schema,
            output_schema=output_schema,
            handler=handler,
            allowed_actor_types=frozenset({ActorType.RESTAURANT_MEMBER}),
            tenant_mode=tenant_mode,
            effect=effect,
            risk=Risk.LOW if effect == Effect.READ else Risk.MEDIUM,
            required_scopes=required_scopes,
            idempotency=(
                IdempotencyMode.NOT_APPLICABLE
                if effect == Effect.READ
                else IdempotencyMode.REQUIRED
            ),
            data_classification="private",
            allowed_disclosure_purposes=frozenset({DISCLOSURE_PURPOSE}),
            rate_limit_class="account_invitations",
            availability=Availability.IMPLEMENTED,
        ))

    def list_mine(_payload, context):
        try:
            rows = service.list_my_pending(user_id=_actor_id(context))
            return {"invitations": [
                {
                    "invitation_id": row.pk,
                    "business_id": row.business_id,
                    "business_name": row.business.name,
                    "role_id": row.role_id,
                    "role_name": row.role.name,
                    "expires_at": _iso(row.expires_at),
                }
                for row in rows
            ]}
        except (InvitationAccessDenied, InvitationConflict, InvitationUnavailable) as exc:
            _raise_domain_error(exc)

    def accept(payload, context):
        try:
            membership_id = service.accept(
                user_id=_actor_id(context),
                invitation_id=payload["invitation_id"],
            )
            return {"accepted": True, "membership_id": membership_id}
        except (InvitationAccessDenied, InvitationConflict, InvitationUnavailable) as exc:
            _raise_domain_error(exc)

    def decline(payload, context):
        try:
            service.decline(
                user_id=_actor_id(context),
                invitation_id=payload["invitation_id"],
            )
            return {"declined": True, "invitation_id": payload["invitation_id"]}
        except (InvitationAccessDenied, InvitationConflict, InvitationUnavailable) as exc:
            _raise_domain_error(exc)

    def create(payload, context):
        try:
            row = service.create(
                actor_id=_actor_id(context),
                business_id=_business_id(context),
                email=payload["email"],
                role_id=payload["invite_role_id"],
            )
            return {
                "created": True,
                "invitation_id": row.pk,
                "status": row.status,
                "expires_at": _iso(row.expires_at),
            }
        except (InvitationAccessDenied, InvitationConflict, InvitationUnavailable) as exc:
            _raise_domain_error(exc)

    def revoke(payload, context):
        try:
            service.revoke(
                actor_id=_actor_id(context),
                business_id=_business_id(context),
                invitation_id=payload["invitation_id"],
                reason=payload.get("reason", ""),
            )
            return {"revoked": True, "invitation_id": payload["invitation_id"]}
        except (InvitationAccessDenied, InvitationConflict, InvitationUnavailable) as exc:
            _raise_domain_error(exc)

    register(
        "invitations.list_mine",
        "List my pending invitations",
        "List only pending, unexpired invitations addressed to the authenticated EatHub account.",
        _EMPTY_INPUT,
        _output_schema({"invitations": {"type": "array", "maxItems": 1000, "items": {
            "type": "object", "additionalProperties": False,
            "required": ["invitation_id", "business_id", "business_name", "role_id", "role_name", "expires_at"],
            "properties": {
                "invitation_id": {"type": "integer"},
                "business_id": {"type": "integer"},
                "business_name": {"type": "string"},
                "role_id": {"type": "integer"},
                "role_name": {"type": "string"},
                "expires_at": {"type": ["string", "null"]},
            },
        }}}, ("invitations",)),
        list_mine, tenant_mode=TenantMode.PUBLIC, effect=Effect.READ,
    )
    register(
        "invitations.accept",
        "Accept an invitation",
        "Accept an invitation addressed to the authenticated EatHub account and activate its business membership.",
        _ID_INPUT,
        _output_schema({"accepted": {"type": "boolean"}, "membership_id": {"type": "integer"}}, ("accepted", "membership_id")),
        accept, tenant_mode=TenantMode.PUBLIC, effect=Effect.WRITE,
    )
    register(
        "invitations.decline",
        "Decline an invitation",
        "Decline an invitation addressed to the authenticated EatHub account.",
        _ID_INPUT,
        _output_schema({"declined": {"type": "boolean"}, "invitation_id": {"type": "integer"}}, ("declined", "invitation_id")),
        decline, tenant_mode=TenantMode.PUBLIC, effect=Effect.WRITE,
    )
    register(
        "invitations.create",
        "Invite an existing EatHub account",
        "Create an in-app invitation for an existing account to join the selected business. Email is only used to locate the account; no email is sent.",
        _CREATE_INPUT,
        _output_schema({
            "created": {"type": "boolean"},
            "invitation_id": {"type": "integer"},
            "status": {"type": "string"},
            "expires_at": {"type": ["string", "null"]},
        }, ("created", "invitation_id", "status", "expires_at")),
        create, tenant_mode=TenantMode.REQUIRED, effect=Effect.WRITE,
        required_scopes=frozenset({"employees.create"}),
    )
    register(
        "invitations.revoke",
        "Revoke a pending invitation",
        "Revoke a pending invitation in the selected business. Only the business Owner may perform this operation.",
        _REVOKE_INPUT,
        _output_schema({"revoked": {"type": "boolean"}, "invitation_id": {"type": "integer"}}, ("revoked", "invitation_id")),
        revoke, tenant_mode=TenantMode.REQUIRED, effect=Effect.WRITE,
        required_scopes=frozenset({"employees.create"}),
    )
    return registry


def build_invitation_oauth_scope_policy() -> OAuthScopePolicy:
    """Return the canonical OAuth scopes for the five invitation capabilities."""
    return OAuthScopePolicy((
        OAuthScopeRequirement(
            capability_id="invitations.list_mine",
            required_scopes=frozenset({"invitation:read"}),
        ),
        OAuthScopeRequirement(
            capability_id="invitations.accept",
            required_scopes=frozenset({"invitation:write"}),
        ),
        OAuthScopeRequirement(
            capability_id="invitations.decline",
            required_scopes=frozenset({"invitation:write"}),
        ),
        OAuthScopeRequirement(
            capability_id="invitations.create",
            required_scopes=frozenset({"invitation:write"}),
        ),
        OAuthScopeRequirement(
            capability_id="invitations.revoke",
            required_scopes=frozenset({"invitation:write"}),
        ),
    ))


INVITATION_PUBLICATION_ALLOWLIST = {
    "invitations.list_mine": ("invitations.list_mine", VERSION),
    "invitations.accept": ("invitations.accept", VERSION),
    "invitations.decline": ("invitations.decline", VERSION),
    "invitations.create": ("invitations.create", VERSION),
    "invitations.revoke": ("invitations.revoke", VERSION),
}
