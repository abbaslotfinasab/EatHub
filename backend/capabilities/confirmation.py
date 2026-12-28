"""Durable, EatHub-owned confirmation challenge lifecycle.

The opaque locator is only a lookup handle, never an authorization credential.
Callers must derive actor identity from an authenticated EatHub session before
calling approve(); MCP transport input, elicitation responses and URL visits
must never be treated as approval evidence.
"""
from __future__ import annotations

import hashlib
import json
import secrets
from datetime import timedelta

from django.db import transaction
from django.utils import timezone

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

_SUPPORTED_EXECUTION_CAPABILITIES = {("orders.update_status", "1.0.0"), ("businesses.update_profile", "1.0.0"), ("employees.update_role", "1.0.0")}
_ORDER_STATUSES = frozenset({
    "confirmed", "preparing", "ready", "completed", "cancelled", "failed",
})
_BUSINESS_PROFILE_FIELDS = {"name": 255, "number": 20, "address": 2000}


def _canonical_execution_payload(*, capability_id: str, version: str, payload: dict) -> dict:
    if (capability_id, version) not in _SUPPORTED_EXECUTION_CAPABILITIES:
        raise CapabilityError("CONFIRMATION_EXECUTION_UNSUPPORTED", "This capability cannot be resumed through confirmation yet.")
    if not isinstance(payload, dict):
        raise CapabilityError("CONFIRMATION_PAYLOAD_INVALID", "The confirmed operation payload is invalid.")
    if capability_id == "orders.update_status":
        if set(payload) != {"order_id", "status"}:
            raise CapabilityError("CONFIRMATION_PAYLOAD_INVALID", "The confirmed operation payload is invalid.")
        order_id, status = payload.get("order_id"), payload.get("status")
        if type(order_id) is not int or order_id < 1 or not isinstance(status, str) or status not in _ORDER_STATUSES:
            raise CapabilityError("CONFIRMATION_PAYLOAD_INVALID", "The confirmed operation payload is invalid.")
        return {"order_id": order_id, "status": status}
    if capability_id == "employees.update_role":\n        if set(payload) != {"membership_id", "role_id"}:\n            raise CapabilityError("CONFIRMATION_PAYLOAD_INVALID", "The confirmed operation payload is invalid.")\n        if any(type(payload.get(field)) is not int or payload[field] < 1 for field in ("membership_id", "role_id")):\n            raise CapabilityError("CONFIRMATION_PAYLOAD_INVALID", "The confirmed operation payload is invalid.")\n        return {"membership_id": payload["membership_id"], "role_id": payload["role_id"]}\n    if not payload or not set(payload).issubset(_BUSINESS_PROFILE_FIELDS):
        raise CapabilityError("CONFIRMATION_PAYLOAD_INVALID", "The confirmed operation payload is invalid.")
    canonical = {}
    for field, value in payload.items():
        if type(value) is not str or len(value) > _BUSINESS_PROFILE_FIELDS[field] or (field == "name" and not value.strip()):
            raise CapabilityError("CONFIRMATION_PAYLOAD_INVALID", "The confirmed operation payload is invalid.")
        canonical[field] = value
    return canonical


def _operation_summary(capability_id: str, payload: dict) -> dict:
    if capability_id == "orders.update_status":
        return {"title": "Update order status", "order_id": payload["order_id"], "target_status": payload["status"]}
    if capability_id == "employees.update_role":\n        return {"title": "Change employee role", "membership_id": payload["membership_id"], "target_role_id": payload["role_id"]}\n    return {"title": "Update business profile", "changes": dict(payload)}



def _digest(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _locator_digest(locator: str) -> str:
    if not isinstance(locator, str) or len(locator) < 32 or len(locator) > 256:
        raise CapabilityError("CONFIRMATION_CHALLENGE_INVALID", "The confirmation challenge is invalid.")
    return _digest(locator)


def _validate_summary(summary: dict) -> None:
    if not isinstance(summary, dict) or not summary:
        raise CapabilityError("CONFIRMATION_SUMMARY_INVALID", "A server-generated operation summary is required.")
    try:
        encoded = json.dumps(summary, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
    except (TypeError, ValueError) as exc:
        raise CapabilityError("CONFIRMATION_SUMMARY_INVALID", "The operation summary is invalid.") from exc
    if len(encoded.encode("utf-8")) > 8192:
        raise CapabilityError("CONFIRMATION_SUMMARY_INVALID", "The operation summary is too large.")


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
        actor: ActorContext,
        tenant: TenantContext,
        idempotency_key: str | None = None,
        operation_summary: dict | None = None,
        execution_payload: dict | None = None,
    ) -> tuple[str, ConfirmationChallenge]:
        if not actor.actor_id or len(input_digest) != 64 or not capability_id or not version:
            raise CapabilityError("CONFIRMATION_CONTEXT_INVALID", "The operation binding is invalid.")

        canonical_payload = None
        if execution_payload is not None:
            if actor.actor_type != ActorType.RESTAURANT_MEMBER or not tenant.business_id or tenant.table_session_id is not None:
                raise CapabilityError("CONFIRMATION_CONTEXT_INVALID", "A verified restaurant member and business are required.")
            canonical_payload = _canonical_execution_payload(
                capability_id=capability_id, version=version, payload=execution_payload,
            )
            if payload_digest(canonical_payload) != input_digest:
                raise CapabilityError("CONFIRMATION_CONTEXT_INVALID", "The operation binding is invalid.")
            operation_summary = _operation_summary(capability_id, canonical_payload)
            idempotency_key = None
        else:
            if not isinstance(idempotency_key, str) or not idempotency_key:
                raise CapabilityError("CONFIRMATION_CONTEXT_INVALID", "A verified actor and idempotency key are required.")
            _validate_summary(operation_summary)

        locator = secrets.token_urlsafe(32)
        with transaction.atomic():
            challenge = ConfirmationChallenge.objects.create(
                locator_digest=_digest(locator),
                capability_id=capability_id,
                capability_version=version,
                input_digest=input_digest,
                actor_id=actor.actor_id,
                business_id=tenant.business_id,
                table_session_id=tenant.table_session_id,
                idempotency_digest=_digest(idempotency_key) if idempotency_key else "0" * 64,
                idempotency_key=idempotency_key or "",
                execution_payload=canonical_payload,
                operation_summary=operation_summary,
                expires_at=timezone.now() + self._ttl,
            )
            if canonical_payload is not None:
                # Server-owned challenge-specific key: internal deduplication only.
                challenge.idempotency_key = f"confirmation:{challenge.pk}:{secrets.token_urlsafe(24)}"
                challenge.idempotency_digest = _digest(challenge.idempotency_key)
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

            # A browser may lose the POST response after the approval transaction
            # commits. Permit the same authenticated actor to observe that durable
            # result again; this does not create new evidence or extend its TTL.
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

        # Raise only after the atomic block commits, otherwise the EXPIRED
        # transition would be rolled back together with the expected API error.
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
        expired = False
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
            if challenge.expires_at <= timezone.now():
                if challenge.status in (ConfirmationChallenge.Status.PENDING, ConfirmationChallenge.Status.APPROVED):
                    challenge.status = ConfirmationChallenge.Status.EXPIRED
                    challenge.save(update_fields=("status",))
                expired = True
            elif challenge.status not in (
                ConfirmationChallenge.Status.PENDING,
                ConfirmationChallenge.Status.APPROVED,
            ):
                raise CapabilityError("CONFIRMATION_CHALLENGE_UNAVAILABLE", "The confirmation request can no longer be revoked.")
            else:
                challenge.status = ConfirmationChallenge.Status.REVOKED
                challenge.save(update_fields=("status",))
        if expired:
            raise CapabilityError("CONFIRMATION_EXPIRED", "The confirmation request has expired.")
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
            raise CapabilityError(
                "CONFIRMATION_CHALLENGE_INVALID",
                "The confirmation challenge is invalid.",
            ) from exc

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
            raise CapabilityError(
                "CONFIRMATION_REQUIRED",
                "A consumed confirmation is required for replay.",
            )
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
            or (challenge.idempotency_key and challenge.idempotency_key != idempotency_key)
            or challenge.approved_at is None
            or challenge.consumed_at is None
        ):
            raise CapabilityError(
                "CONFIRMATION_BINDING_MISMATCH",
                "The consumed confirmation does not match this exact operation.",
            )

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
            # The caller owns the outer transaction; expiry is enforced by expires_at.
            # Persisting EXPIRED here would be rolled back with the rejected execution.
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
            or (challenge.idempotency_key and challenge.idempotency_key != idempotency_key)
        ):
            raise CapabilityError("CONFIRMATION_BINDING_MISMATCH", "The confirmation does not match this exact operation.")

        challenge.status = ConfirmationChallenge.Status.CONSUMED
        challenge.consumed_at = now
        challenge.save(update_fields=("status", "consumed_at"))
        return OperationEvidence(
            capability_id=capability_id,
            version=version,
            input_digest=input_digest,
            actor_id=actor.actor_id,
            business_id=tenant.business_id,
            table_session_id=tenant.table_session_id,
            verified_by_actor_id=actor.actor_id,
        )
