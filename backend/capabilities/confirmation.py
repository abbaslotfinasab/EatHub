"""Durable, EatHub-owned confirmation challenge lifecycle.

The opaque locator is only a lookup handle, never an authorization credential.
Only capability-specific, schema-validated values may be persisted for later
execution. MCP transport input and elicitation responses are never approval
evidence.
"""
from __future__ import annotations

import hashlib
import json
import secrets
from datetime import timedelta

from django.db import transaction
from django.utils import timezone

from accounts.currencies import CURRENCY_MINOR_UNITS
from capabilities.models import ConfirmationChallenge
from capabilities.types import (
    ActorContext,
    ActorType,
    CapabilityError,
    OperationEvidence,
    TenantContext,
    payload_digest,
)


DEFAULT_CONFIRMATION_TTL = timedelta(minutes=5)
_SUPPORTED_EXECUTION_CAPABILITIES = {
    ("orders.update_status", "1.0.0"),
    ("businesses.update_profile", "1.0.0"),
    ("businesses.update_currency", "1.0.0"),
    ("tax_policy.execute_lifecycle_confirmation", "1.0.0"),
    ("employees.update_role", "1.0.0"),
    ("employees.deactivate", "1.0.0"),
}
_ORDER_STATUSES = frozenset({
    "confirmed", "preparing", "ready", "completed", "cancelled", "failed",
})
_EMPLOYEE_ROLE_FIELDS = {"membership_id", "role_id"}
_EMPLOYEE_DEACTIVATION_FIELDS = {"membership_id"}
_BUSINESS_PROFILE_FIELDS = {
    "name": (str, 255),
    "number": (str, 20),
    "address": (str, 2000),
}


def _digest(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _locator_digest(locator: str) -> str:
    if not isinstance(locator, str) or len(locator) < 32 or len(locator) > 256:
        raise CapabilityError("CONFIRMATION_CHALLENGE_INVALID", "The confirmation challenge is invalid.")
    return _digest(locator)


def _canonical_execution_payload(*, capability_id: str, version: str, payload) -> dict:
    if (capability_id, version) not in _SUPPORTED_EXECUTION_CAPABILITIES:
        raise CapabilityError(
            "CONFIRMATION_EXECUTION_UNSUPPORTED",
            "This capability cannot be resumed through confirmation yet.",
        )
    if not isinstance(payload, dict):
        raise CapabilityError("CONFIRMATION_PAYLOAD_INVALID", "The confirmed operation payload is invalid.")

    if capability_id == "orders.update_status":
        if set(payload) != {"order_id", "status"}:
            raise CapabilityError("CONFIRMATION_PAYLOAD_INVALID", "The confirmed operation payload is invalid.")
        order_id = payload.get("order_id")
        status = payload.get("status")
        if (
            type(order_id) is not int
            or order_id < 1
            or not isinstance(status, str)
            or status not in _ORDER_STATUSES
        ):
            raise CapabilityError("CONFIRMATION_PAYLOAD_INVALID", "The confirmed operation payload is invalid.")
        return {"order_id": order_id, "status": status}

    if capability_id == "employees.deactivate":
        if set(payload) != _EMPLOYEE_DEACTIVATION_FIELDS:
            raise CapabilityError("CONFIRMATION_PAYLOAD_INVALID", "The confirmed operation payload is invalid.")
        membership_id = payload.get("membership_id")
        if type(membership_id) is not int or membership_id < 1:
            raise CapabilityError("CONFIRMATION_PAYLOAD_INVALID", "The confirmed operation payload is invalid.")
        return {"membership_id": membership_id}

    if capability_id == "employees.update_role":
        if set(payload) != _EMPLOYEE_ROLE_FIELDS:
            raise CapabilityError("CONFIRMATION_PAYLOAD_INVALID", "The confirmed operation payload is invalid.")
        if any(type(payload.get(field)) is not int or payload[field] < 1 for field in _EMPLOYEE_ROLE_FIELDS):
            raise CapabilityError("CONFIRMATION_PAYLOAD_INVALID", "The confirmed operation payload is invalid.")
        return {"membership_id": payload["membership_id"], "role_id": payload["role_id"]}

    if capability_id == "businesses.update_currency":
        if set(payload) != {"currency_code"} or payload.get("currency_code") not in CURRENCY_MINOR_UNITS:
            raise CapabilityError("CONFIRMATION_PAYLOAD_INVALID", "The confirmed operation payload is invalid.")
        return {"currency_code": payload["currency_code"]}

    if capability_id == "tax_policy.execute_lifecycle_confirmation":
        if set(payload) != {"action", "confirmation_id"}:
            raise CapabilityError("CONFIRMATION_PAYLOAD_INVALID", "The confirmed operation payload is invalid.")
        if (
            payload.get("action") not in {"publish", "retire"}
            or type(payload.get("confirmation_id")) is not int
            or payload["confirmation_id"] < 1
        ):
            raise CapabilityError("CONFIRMATION_PAYLOAD_INVALID", "The confirmed operation payload is invalid.")
        return {
            "action": payload["action"],
            "confirmation_id": payload["confirmation_id"],
        }

    # Business profile writes are partial updates. Only these text fields are
    # persisted; file/storage operations and identity/tenant selectors are
    # deliberately excluded from the confirmation contract.
    if not payload or not set(payload).issubset(_BUSINESS_PROFILE_FIELDS):
        raise CapabilityError("CONFIRMATION_PAYLOAD_INVALID", "The confirmed operation payload is invalid.")
    canonical = {}
    for field, value in payload.items():
        expected_type, max_length = _BUSINESS_PROFILE_FIELDS[field]
        if (
            type(value) is not expected_type
            or len(value) > max_length
            or (field == "name" and not value.strip())
        ):
            raise CapabilityError("CONFIRMATION_PAYLOAD_INVALID", "The confirmed operation payload is invalid.")
        canonical[field] = value
    return canonical


def _operation_summary(capability_id: str, payload: dict, *, display_context: dict | None = None) -> dict:
    # Constructed entirely by EatHub from the canonical allowlisted payload
    # and, for employee role changes, tenant-scoped labels resolved by the server.
    if capability_id == "orders.update_status":
        return {
            "title": "Update order status",
            "order_id": payload["order_id"],
            "target_status": payload["status"],
        }
    if capability_id == "employees.deactivate":
        context = display_context if isinstance(display_context, dict) else {}
        return {
            "title": "Deactivate employee membership",
            "employee_name": context.get("employee_name", "Employee"),
            "membership_id": payload["membership_id"],
            "current_role_name": context.get("current_role_name", "Current role"),
        }
    if capability_id == "employees.update_role":
        context = display_context if isinstance(display_context, dict) else {}
        return {
            "title": "Change employee role",
            "employee_name": context.get("employee_name", "Employee"),
            "membership_id": payload["membership_id"],
            "current_role_name": context.get("current_role_name", "Current role"),
            "target_role_name": context.get("target_role_name", "Selected role"),
            "target_role_id": payload["role_id"],
        }
    if capability_id == "businesses.update_currency":
        return {
            "title": "Update restaurant currency",
            "currency_code": payload["currency_code"],
        }
    if capability_id == "tax_policy.execute_lifecycle_confirmation":
        context = display_context if isinstance(display_context, dict) else {}
        return {
            "title": "Publish Tax Policy" if payload["action"] == "publish" else "Retire Tax Policy",
            "policy_version": context.get("policy_version"),
            "jurisdiction": context.get("jurisdiction"),
            "effective_from": context.get("effective_from"),
            "effective_to": context.get("effective_to"),
        }
    return {
        "title": "Update business profile",
        "changes": dict(payload),
    }

class ConfirmationEvidenceService:
    """Issue, approve and consume exact-operation challenges in PostgreSQL."""

    def __init__(self, *, ttl=DEFAULT_CONFIRMATION_TTL):
        if not isinstance(ttl, timedelta) or ttl <= timedelta(0) or ttl > timedelta(minutes=15):
            raise ValueError("Confirmation challenge TTL must be positive and no longer than 15 minutes.")
        self._ttl = ttl

    def issue(
        self,
        *,
        capability_id: str,
        version: str,
        input_digest: str,
        execution_payload: dict,
        actor: ActorContext,
        tenant: TenantContext,
    ) -> tuple[str, ConfirmationChallenge]:
        if (
            actor.actor_type != ActorType.RESTAURANT_MEMBER
            or not actor.actor_id
            or not tenant.business_id
            or tenant.table_session_id is not None
            or not capability_id
            or not version
        ):
            raise CapabilityError("CONFIRMATION_CONTEXT_INVALID", "A verified restaurant member and business are required.")
        canonical_payload = _canonical_execution_payload(
            capability_id=capability_id,
            version=version,
            payload=execution_payload,
        )
        canonical_digest = payload_digest(canonical_payload)
        if not isinstance(input_digest, str) or input_digest != canonical_digest:
            raise CapabilityError("CONFIRMATION_CONTEXT_INVALID", "The operation binding is invalid.")

        issued_at = timezone.now()
        confirmation_expires_at = issued_at + self._ttl
        display_context = None
        expected_current_role_id = None
        expected_membership_active = None
        if capability_id == "employees.deactivate":
            from accounts.models import Membership
            membership = (
                Membership.objects.select_related("user", "role")
                .filter(
                    pk=canonical_payload["membership_id"],
                    business_id=tenant.business_id,
                    is_active=True,
                    user__is_active=True,
                )
                .first()
            )
            if membership is None or str(membership.business_id) != str(tenant.business_id) or str(membership.user_id) == str(actor.actor_id):
                raise CapabilityError(
                    "CONFIRMATION_TARGET_UNAVAILABLE",
                    "The selected employee is unavailable for deactivation in this business.",
                )
            expected_membership_active = membership.is_active
            expected_current_role_id = membership.role_id
            display_context = {
                "employee_name": membership.user.name,
                "current_role_name": membership.role.name,
            }
        elif capability_id == "tax_policy.execute_lifecycle_confirmation":
            from tax_policy.models import TaxPolicyConfirmationChallenge

            tax_confirmation = (
                TaxPolicyConfirmationChallenge.objects.select_related("policy_version")
                .filter(
                    pk=canonical_payload["confirmation_id"],
                    business_id=tenant.business_id,
                    actor_id=actor.actor_id,
                    action=canonical_payload["action"],
                    consumed_at__isnull=True,
                    expires_at__gt=issued_at,
                )
                .first()
            )
            if tax_confirmation is None:
                raise CapabilityError(
                    "CONFIRMATION_TARGET_UNAVAILABLE",
                    "The Tax Policy request is no longer available for confirmation.",
                )
            confirmation_expires_at = min(
                confirmation_expires_at,
                tax_confirmation.expires_at,
            )
            policy = tax_confirmation.policy_version
            display_context = {
                "policy_version": policy.version,
                "jurisdiction": policy.jurisdiction_code,
                "effective_from": policy.effective_from.isoformat(),
                "effective_to": (
                    tax_confirmation.requested_effective_to.isoformat()
                    if tax_confirmation.requested_effective_to
                    else policy.effective_to.isoformat() if policy.effective_to else None
                ),
            }
        elif capability_id == "employees.update_role":
            # Never trust model-supplied labels. Resolve the employee and target
            # role from the authenticated tenant so the approval screen names
            # the exact person and role represented by the persisted IDs.
            from accounts.models import Membership, Role

            membership = (
                Membership.objects.select_related("user", "role")
                .filter(
                    pk=canonical_payload["membership_id"],
                    business_id=tenant.business_id,
                    is_active=True,
                    user__is_active=True,
                )
                .first()
            )
            target_role = Role.objects.filter(
                pk=canonical_payload["role_id"],
                business_id=tenant.business_id,
            ).first()
            if (
                membership is None
                or str(membership.role.business_id) != str(tenant.business_id)
                or target_role is None
                or target_role.code == "OWNER"
            ):
                raise CapabilityError(
                    "CONFIRMATION_TARGET_UNAVAILABLE",
                    "The selected employee or role is unavailable in this business.",
                )
            expected_current_role_id = membership.role_id
            display_context = {
                "employee_name": membership.user.name,
                "current_role_name": membership.role.name,
                "target_role_name": target_role.name,
            }

        # This server-only precondition is stored beside the canonical user
        # payload. It is not part of the MCP input schema or user input digest.
        stored_execution_payload = dict(canonical_payload)
        if capability_id == "employees.update_role":
            stored_execution_payload["_expected_current_role_id"] = expected_current_role_id
        elif capability_id == "employees.deactivate":
            stored_execution_payload["_expected_membership_active"] = expected_membership_active
            stored_execution_payload["_expected_current_role_id"] = expected_current_role_id

        locator = secrets.token_urlsafe(32)
        with transaction.atomic():
            challenge = ConfirmationChallenge.objects.create(
                locator_digest=_digest(locator),
                capability_id=capability_id,
                capability_version=version,
                input_digest=canonical_digest,
                actor_id=actor.actor_id,
                business_id=tenant.business_id,
                table_session_id=tenant.table_session_id,
                idempotency_digest="0" * 64,
                operation_summary=_operation_summary(capability_id, canonical_payload, display_context=display_context),
                execution_payload=stored_execution_payload,
                expires_at=confirmation_expires_at,
            )
            # The key is generated by the server and namespaced by the persisted
            # challenge identity. It is a deduplication token, never authorization.
            idempotency_key = f"confirmation:{challenge.pk}:{secrets.token_urlsafe(24)}"
            challenge.idempotency_key = idempotency_key
            challenge.idempotency_digest = _digest(idempotency_key)
            challenge.save(update_fields=("idempotency_key", "idempotency_digest"))
        return locator, challenge

    def approve(
        self,
        *,
        locator: str,
        authenticated_actor: ActorContext,
        tenant: TenantContext,
    ) -> ConfirmationChallenge:
        """Approve only when caller supplies identity from an authenticated EatHub session."""
        if not authenticated_actor.actor_id:
            raise CapabilityError("CONFIRMATION_ACTOR_MISMATCH", "Sign in to confirm this operation.")
        expired = False
        with transaction.atomic():
            try:
                challenge = ConfirmationChallenge.objects.select_for_update().get(
                    locator_digest=_locator_digest(locator)
                )
            except ConfirmationChallenge.DoesNotExist as exc:
                raise CapabilityError("CONFIRMATION_CHALLENGE_INVALID", "The confirmation challenge is invalid.") from exc

            now = timezone.now()
            if (
                challenge.actor_id != authenticated_actor.actor_id
                or challenge.business_id != tenant.business_id
                or challenge.table_session_id != tenant.table_session_id
            ):
                raise CapabilityError("CONFIRMATION_ACTOR_MISMATCH", "This confirmation belongs to another account or context.")

            if challenge.status == ConfirmationChallenge.Status.CONSUMED:
                if (
                    challenge.approved_by_actor_id != authenticated_actor.actor_id
                    or challenge.approved_at is None
                    or challenge.consumed_at is None
                ):
                    raise CapabilityError("CONFIRMATION_CHALLENGE_UNAVAILABLE", "The confirmation request is no longer available.")
                return challenge

            if challenge.status == ConfirmationChallenge.Status.APPROVED:
                if (
                    challenge.approved_by_actor_id != authenticated_actor.actor_id
                    or challenge.approved_at is None
                ):
                    raise CapabilityError("CONFIRMATION_ACTOR_MISMATCH", "This confirmation belongs to another account or context.")
                if challenge.expires_at <= now:
                    challenge.status = ConfirmationChallenge.Status.EXPIRED
                    challenge.save(update_fields=("status",))
                    expired = True
                else:
                    return challenge
            elif challenge.status != ConfirmationChallenge.Status.PENDING:
                raise CapabilityError("CONFIRMATION_CHALLENGE_UNAVAILABLE", "The confirmation request is no longer available.")
            elif challenge.expires_at <= now:
                challenge.status = ConfirmationChallenge.Status.EXPIRED
                challenge.save(update_fields=("status",))
                expired = True

            if not expired:
                challenge.status = ConfirmationChallenge.Status.APPROVED
                challenge.approved_at = now
                challenge.approved_by_actor_id = authenticated_actor.actor_id
                challenge.save(update_fields=("status", "approved_at", "approved_by_actor_id"))

        if expired:
            raise CapabilityError("CONFIRMATION_EXPIRED", "The confirmation request has expired.")
        return challenge

    def revoke(
        self,
        *,
        locator: str,
        authenticated_actor: ActorContext,
        tenant: TenantContext,
    ) -> ConfirmationChallenge:
        """Allow the same authenticated actor to invalidate an unconsumed challenge."""
        if not authenticated_actor.actor_id:
            raise CapabilityError("CONFIRMATION_ACTOR_MISMATCH", "Sign in to revoke this operation.")
        with transaction.atomic():
            try:
                challenge = ConfirmationChallenge.objects.select_for_update().get(
                    locator_digest=_locator_digest(locator)
                )
            except ConfirmationChallenge.DoesNotExist as exc:
                raise CapabilityError("CONFIRMATION_CHALLENGE_INVALID", "The confirmation challenge is invalid.") from exc

            if (
                challenge.actor_id != authenticated_actor.actor_id
                or challenge.business_id != tenant.business_id
                or challenge.table_session_id != tenant.table_session_id
            ):
                raise CapabilityError("CONFIRMATION_ACTOR_MISMATCH", "This confirmation belongs to another account or context.")
            if challenge.status not in (
                ConfirmationChallenge.Status.PENDING,
                ConfirmationChallenge.Status.APPROVED,
            ):
                raise CapabilityError("CONFIRMATION_CHALLENGE_UNAVAILABLE", "The confirmation request can no longer be revoked.")

            challenge.status = ConfirmationChallenge.Status.REVOKED
            challenge.save(update_fields=("status",))
            return challenge

    def lock_challenge_for_execution(self, *, locator: str) -> ConfirmationChallenge:
        """Lock a challenge for the full execution/replay decision transaction."""
        if not transaction.get_connection().in_atomic_block:
            raise RuntimeError("Confirmation execution requires an outer database transaction.")
        try:
            return ConfirmationChallenge.objects.select_for_update().get(
                locator_digest=_locator_digest(locator)
            )
        except ConfirmationChallenge.DoesNotExist as exc:
            raise CapabilityError("CONFIRMATION_CHALLENGE_INVALID", "The confirmation challenge is invalid.") from exc

    def assert_consumed_binding(
        self,
        *,
        challenge: ConfirmationChallenge,
        actor: ActorContext,
        tenant: TenantContext,
        capability_id: str,
        version: str,
        input_digest: str,
        idempotency_key: str,
    ) -> None:
        """Validate a consumed challenge before permitting an idempotent replay."""
        if not transaction.get_connection().in_atomic_block:
            raise RuntimeError("Consumed challenge replay validation requires an outer transaction.")
        if challenge.status != ConfirmationChallenge.Status.CONSUMED:
            raise CapabilityError("CONFIRMATION_REQUIRED", "A consumed confirmation is required for replay.")
        if (
            not actor.actor_id
            or challenge.actor_id != actor.actor_id
            or challenge.approved_by_actor_id != actor.actor_id
            or challenge.business_id != tenant.business_id
            or challenge.table_session_id != tenant.table_session_id
            or challenge.capability_id != capability_id
            or challenge.capability_version != version
            or challenge.input_digest != input_digest
            or challenge.idempotency_digest != _digest(idempotency_key)
            or challenge.approved_at is None
            or challenge.consumed_at is None
        ):
            raise CapabilityError("CONFIRMATION_BINDING_MISMATCH", "The consumed confirmation does not match this exact operation.")

    def consume_for_execution(
        self,
        *,
        locator: str,
        actor: ActorContext,
        tenant: TenantContext,
        capability_id: str,
        version: str,
        input_digest: str,
        idempotency_key: str,
    ) -> OperationEvidence:
        """Consume once; caller MUST invoke dispatcher in this same outer transaction."""
        if not transaction.get_connection().in_atomic_block:
            raise RuntimeError("Confirmation consumption must run inside the domain execution transaction.")
        try:
            challenge = ConfirmationChallenge.objects.select_for_update().get(
                locator_digest=_locator_digest(locator)
            )
        except ConfirmationChallenge.DoesNotExist as exc:
            raise CapabilityError("CONFIRMATION_CHALLENGE_INVALID", "The confirmation challenge is invalid.") from exc

        now = timezone.now()
        if challenge.expires_at <= now:
            challenge.status = ConfirmationChallenge.Status.EXPIRED
            challenge.save(update_fields=("status",))
            raise CapabilityError("CONFIRMATION_EXPIRED", "The confirmation request has expired.")
        if challenge.status != ConfirmationChallenge.Status.APPROVED:
            raise CapabilityError("CONFIRMATION_REQUIRED", "A fresh approved confirmation is required.")
        if (
            challenge.actor_id != actor.actor_id
            or challenge.approved_by_actor_id != actor.actor_id
            or challenge.business_id != tenant.business_id
            or challenge.table_session_id != tenant.table_session_id
            or challenge.capability_id != capability_id
            or challenge.capability_version != version
            or challenge.input_digest != input_digest
            or challenge.idempotency_digest != _digest(idempotency_key)
            or challenge.idempotency_key != idempotency_key
        ):
            raise CapabilityError("CONFIRMATION_BINDING_MISMATCH", "The confirmation does not match this exact operation.")

        challenge.status = ConfirmationChallenge.Status.CONSUMED
        challenge.consumed_at = now
        challenge.save(update_fields=("status", "consumed_at"))
        expected_current_role_id = None
        expected_membership_active = None
        if capability_id == "employees.update_role":
            payload = challenge.execution_payload
            expected_current_role_id = payload.get("_expected_current_role_id") if isinstance(payload, dict) else None
            if type(expected_current_role_id) is not int or expected_current_role_id < 1:
                raise CapabilityError(
                    "CONFIRMATION_BINDING_MISMATCH",
                    "The confirmed employee role state is invalid.",
                )
        elif capability_id == "employees.deactivate":
            payload = challenge.execution_payload
            expected_membership_active = payload.get("_expected_membership_active") if isinstance(payload, dict) else None
            expected_current_role_id = payload.get("_expected_current_role_id") if isinstance(payload, dict) else None
            if (
                type(expected_membership_active) is not bool or expected_membership_active is not True
                or type(expected_current_role_id) is not int or expected_current_role_id < 1
            ):
                raise CapabilityError(
                    "CONFIRMATION_BINDING_MISMATCH",
                    "The confirmed employee membership state is invalid.",
                )
        return OperationEvidence(
            capability_id=capability_id,
            version=version,
            input_digest=input_digest,
            actor_id=actor.actor_id,
            business_id=tenant.business_id,
            table_session_id=tenant.table_session_id,
            verified_by_actor_id=actor.actor_id,
            expected_current_role_id=expected_current_role_id,
            expected_membership_active=expected_membership_active,
        )
