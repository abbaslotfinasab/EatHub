from __future__ import annotations

import hashlib
import uuid

from django.http import Http404
from django.utils import timezone
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from accounts.tenant_context import BusinessAccessDenied, resolve_tenant_context
from capabilities.confirmation import ConfirmationEvidenceService
from capabilities.models import ConfirmationChallenge, IdempotencyRecord
from capabilities.types import (
    ActorContext,
    ActorType,
    CapabilityError,
    ExecutionContext,
    TenantContext,
    payload_digest,
)


def _load_challenge(locator: str) -> ConfirmationChallenge:
    if not isinstance(locator, str) or not 32 <= len(locator) <= 256:
        raise Http404
    digest = hashlib.sha256(locator.encode("utf-8")).hexdigest()
    try:
        return ConfirmationChallenge.objects.get(locator_digest=digest)
    except ConfirmationChallenge.DoesNotExist as exc:
        raise Http404 from exc


def _trusted_context(*, request, challenge):
    # This endpoint intentionally supports restaurant-member operations only.
    # Table-session confirmation needs a separate authenticated table context.
    if challenge.table_session_id is not None:
        raise Http404
    if str(request.user.pk) != challenge.actor_id or not challenge.business_id:
        raise Http404
    try:
        tenant = resolve_tenant_context(
            user=request.user,
            business_id=challenge.business_id,
        )
    except BusinessAccessDenied as exc:
        raise Http404 from exc
    return (
        ActorContext(
            actor_type=ActorType.RESTAURANT_MEMBER,
            actor_id=str(request.user.pk),
            permissions=frozenset(tenant.permissions),
        ),
        TenantContext(business_id=str(tenant.business_id)),
    )


def _execute_approved_challenge(*, locator: str, challenge, actor, tenant):
    """Execute only the immutable server-stored payload under fresh trusted context."""
    payload = challenge.execution_payload
    if (
        not isinstance(payload, dict)
        or not challenge.idempotency_key
        or challenge.capability_version != "1.0.0"
    ):
        raise CapabilityError(
            "CONFIRMATION_EXECUTION_UNSUPPORTED",
            "This confirmation request cannot be executed through this endpoint.",
        )

    # Imports stay local so reading/approving confirmation challenges does not
    # eagerly compose the domain runtime or connect to its rate-limit backend.
    from capabilities.confirmation_execution import DjangoConfirmationExecutor
    from capabilities.django_composition import build_django_capability_dispatcher

    if challenge.capability_id == "orders.update_status":
        from products.capabilities.orders_update_status import (
            build_restaurant_member_order_status_update_registry,
        )
        registry = build_restaurant_member_order_status_update_registry()
    elif challenge.capability_id == "orders.cancel":
        from products.capabilities.orders_cancel import (
            build_restaurant_member_order_cancel_registry,
        )
        registry = build_restaurant_member_order_cancel_registry()
    else:
        raise CapabilityError(
            "CONFIRMATION_EXECUTION_UNSUPPORTED",
            "This confirmation request cannot be executed through this endpoint.",
        )

    dispatcher = build_django_capability_dispatcher(registry=registry)
    request_id = uuid.uuid4().hex
    context = ExecutionContext(
        actor=actor,
        tenant=tenant,
        channel="web",
        disclosure_purpose="restaurant_order_management",
        request_id=request_id,
        correlation_id=uuid.uuid4().hex,
        idempotency_key=challenge.idempotency_key,
    )
    return DjangoConfirmationExecutor().execute(
        dispatcher=dispatcher,
        locator=locator,
        capability_id=challenge.capability_id,
        version=challenge.capability_version,
        input_data=payload,
        context=context,
    )


def _error_status(exc: CapabilityError) -> int:
    if exc.code == "CONFIRMATION_EXPIRED":
        return 410
    if exc.code in {"PERMISSION_DENIED", "ACTOR_NOT_ALLOWED"}:
        return 403
    if exc.retryable or exc.code.endswith("_BACKEND_UNAVAILABLE"):
        return 503
    return 409


def _no_store(response):
    response["Cache-Control"] = "no-store"
    response["Referrer-Policy"] = "no-referrer"
    return response


def _completed_result_for_challenge(*, challenge, actor, tenant):
    """Read an already-committed result; this function never creates or executes."""
    if (
        challenge.status != ConfirmationChallenge.Status.CONSUMED
        or challenge.consumed_at is None
        or challenge.approved_by_actor_id != actor.actor_id
        or challenge.approved_at is None
        or challenge.capability_id not in {"orders.update_status", "orders.cancel"}
        or challenge.capability_version != "1.0.0"
        or not isinstance(challenge.execution_payload, dict)
        or not challenge.idempotency_key
    ):
        return None

    key_digest = hashlib.sha256(challenge.idempotency_key.encode("utf-8")).hexdigest()
    if key_digest != challenge.idempotency_digest:
        return None

    scope = (
        f"{challenge.capability_id}@{challenge.capability_version}:"
        f"{actor.actor_id}:{tenant.business_id}:no-session"
    )
    fingerprint = payload_digest(challenge.execution_payload)
    try:
        record = IdempotencyRecord.objects.get(scope=scope, key=challenge.idempotency_key)
    except IdempotencyRecord.DoesNotExist:
        return None

    if (
        record.fingerprint != fingerprint
        or record.completed_at is None
        or not isinstance(record.result, dict)
        or set(record.result) != {"id", "status"}
        or type(record.result.get("id")) is not int
        or record.result["id"] < 1
        or not isinstance(record.result.get("status"), str)
        or record.result["status"] not in {
            "pending", "confirmed", "preparing", "ready",
            "completed", "cancelled", "failed",
        }
    ):
        return None
    return dict(record.result)


class ConfirmationChallengeAPIView(APIView):
    """Authenticated EatHub confirmation surface; the locator is never authority."""

    permission_classes = [IsAuthenticated]

    def get(self, request, locator: str):
        challenge = _load_challenge(locator)
        _trusted_context(request=request, challenge=challenge)
        if challenge.expires_at <= timezone.now():
            return _no_store(Response(
                {"code": "CONFIRMATION_EXPIRED", "detail": "This confirmation request has expired."},
                status=410,
            ))
        if challenge.status != ConfirmationChallenge.Status.PENDING:
            return _no_store(Response(
                {"code": "CONFIRMATION_UNAVAILABLE", "detail": "This confirmation request is no longer available."},
                status=409,
            ))
        response = Response({
            "capability": challenge.capability_id,
            "version": challenge.capability_version,
            "operation": challenge.operation_summary,
            "expires_at": challenge.expires_at,
        })
        return _no_store(response)

    def post(self, request, locator: str):
        challenge = _load_challenge(locator)
        actor, tenant = _trusted_context(request=request, challenge=challenge)
        try:
            approved = ConfirmationEvidenceService().approve(
                locator=locator,
                authenticated_actor=actor,
                tenant=tenant,
            )
            result = _execute_approved_challenge(
                locator=locator,
                challenge=approved,
                actor=actor,
                tenant=tenant,
            )
        except CapabilityError as exc:
            return _no_store(Response(
                {"code": exc.code, "detail": exc.message},
                status=_error_status(exc),
            ))
        return _no_store(Response({
            "status": "completed",
            "capability": approved.capability_id,
            "version": approved.capability_version,
            "result": dict(result.data),
        }))


class ConfirmationCompletedResultAPIView(APIView):
    """Read only the committed result bound to this consumed challenge."""

    permission_classes = [IsAuthenticated]

    def get(self, request, locator: str):
        challenge = _load_challenge(locator)
        actor, tenant = _trusted_context(request=request, challenge=challenge)
        result = _completed_result_for_challenge(
            challenge=challenge,
            actor=actor,
            tenant=tenant,
        )
        if result is None:
            return _no_store(Response(
                {"code": "CONFIRMATION_RESULT_UNAVAILABLE", "detail": "No completed result is available for this confirmation."},
                status=409,
            ))
        return _no_store(Response({
            "status": "completed",
            "capability": challenge.capability_id,
            "version": challenge.capability_version,
            "result": result,
        }))
