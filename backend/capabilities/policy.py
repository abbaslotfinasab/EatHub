from __future__ import annotations

from capabilities.registry import CapabilityDefinition
from capabilities.types import (
    ActorType, Availability, CapabilityError, ConfirmationMode,
    IdempotencyMode, TenantMode, ExecutionContext, Risk, payload_digest,
)


class CapabilityPolicy:
    """Fail-closed actor, tenant, permission, consent and confirmation checks."""

    def authorize(self, definition: CapabilityDefinition, context: ExecutionContext,
                  input_data: dict, *, require_confirmation: bool = True,
                  allow_confirmation_only: bool = False,
                  require_idempotency: bool = True) -> None:
        confirmed_only_execution = (
            definition.availability == Availability.CONFIRMATION_ONLY
            and require_confirmation
            and context.confirmation is not None
        )
        available = definition.availability == Availability.IMPLEMENTED or (
            definition.availability == Availability.CONFIRMATION_ONLY
            and (allow_confirmation_only or confirmed_only_execution)
        )
        if not available:
            raise CapabilityError("CAPABILITY_DISABLED", "The capability is not enabled.")

        if context.actor.actor_type not in definition.allowed_actor_types:
            raise CapabilityError("ACTOR_NOT_ALLOWED", "This actor cannot invoke the capability.")

        tenant = context.tenant
        if definition.tenant_mode == TenantMode.REQUIRED and not tenant.business_id:
            raise CapabilityError("TENANT_CONTEXT_INVALID", "A verified restaurant context is required.")
        if definition.tenant_mode == TenantMode.TABLE_SESSION:
            if not tenant.business_id or not tenant.table_session_id:
                raise CapabilityError("TENANT_CONTEXT_INVALID", "A valid table session is required.")
        if definition.tenant_mode == TenantMode.PLATFORM:
            if context.actor.actor_type != ActorType.PLATFORM_OPERATOR or tenant.business_id:
                raise CapabilityError("TENANT_CONTEXT_INVALID", "A separate platform context is required.")
        if definition.tenant_mode != TenantMode.PLATFORM and context.actor.actor_type == ActorType.PLATFORM_OPERATOR:
            raise CapabilityError("ACTOR_NOT_ALLOWED", "Platform actors cannot use restaurant capabilities.")

        if context.disclosure_purpose not in definition.allowed_disclosure_purposes:
            raise CapabilityError("DISCLOSURE_PURPOSE_NOT_ALLOWED", "The requested data-use purpose is not allowed.")

        if definition.risk == Risk.HIGH and definition.confirmation == ConfirmationMode.NONE:
            raise CapabilityError("RISK_POLICY_INVALID", "High-risk capabilities require explicit confirmation.")
        if definition.risk == Risk.CRITICAL and definition.confirmation != ConfirmationMode.OPERATOR:
            raise CapabilityError("RISK_POLICY_INVALID", "Critical capabilities require operator confirmation.")

        if not definition.required_scopes.issubset(context.actor.permissions):
            raise CapabilityError("PERMISSION_DENIED", "The required permission is not granted.")

        digest = payload_digest(input_data)
        if definition.requires_consent:
            evidence = context.consent
            if evidence is None or not evidence.matches(
                capability_id=definition.capability_id, version=definition.version,
                input_digest=digest, actor=context.actor, tenant=tenant,
            ):
                raise CapabilityError("CONSENT_REQUIRED", "Valid consent for this exact operation is required.")

        if require_confirmation and definition.confirmation == ConfirmationMode.EXPLICIT_USER:
            evidence = context.confirmation
            if evidence is None or not evidence.matches(
                capability_id=definition.capability_id, version=definition.version,
                input_digest=digest, actor=context.actor, tenant=tenant,
            ) or evidence.verified_by_actor_id != context.actor.actor_id:
                raise CapabilityError("CONFIRMATION_REQUIRED", "Explicit confirmation for this operation is required.")
        elif require_confirmation and definition.confirmation == ConfirmationMode.OPERATOR:
            evidence = context.confirmation
            if (context.actor.actor_type != ActorType.RESTAURANT_MEMBER or evidence is None
                or not evidence.matches(
                    capability_id=definition.capability_id, version=definition.version,
                    input_digest=digest, actor=context.actor, tenant=tenant,
                ) or evidence.verified_by_actor_id != context.actor.actor_id):
                raise CapabilityError("CONFIRMATION_REQUIRED", "Authorized operator confirmation is required.")

        if require_idempotency and definition.idempotency == IdempotencyMode.REQUIRED and not context.idempotency_key:
            raise CapabilityError("IDEMPOTENCY_KEY_REQUIRED", "An idempotency key is required.")
