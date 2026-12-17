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
from capabilities.confirmation_execution import DjangoConfirmationExecutor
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


def _build_confirmation_dispatcher():
    """Compose the canonical dispatcher for the first explicitly supported write.

    The order-status capability is a separate dependency branch/PR and must be
    present in the integration stack before this path is enabled.
    """
    from capabilities.django_composition import build_django_capability_dispatcher
    from products.capabilities.orders_update_status import (
        build_restaurant_member_order_status_update_registry,
    )

    return build_django_capability_dispatcher(
        registry=build_restaurant_member_order_status_update_registry(),
    )


_COMPLETED_ORDER_STATUSES = frozenset({
    "pending", "confirmed", "preparing", "ready",
    "completed", "cancelled", "failed",
})


def _completed_execution_result(*, challenge, actor, tenant):
    """Read the already-committed result; never creates or replays execution."""
    if (
        challenge.capability_id != "orders.update_status"
        or challenge.capability_version != "1.0.0"
        or challenge.status != ConfirmationChallenge.Status.CONSUMED
        or not isinstance(challenge.execution_payload, dict)
        or set(challenge.execution_payload) != {"order_id", "status"}
        or type(challenge.execution_payload.get("order_id")) is not int
        or challenge.execution_payload["order_id"] < 1
        or challenge.execution_payload.get("status") not in _COMPLETED_ORDER_STATUSES
        or not isinstance(challenge.idempotency_key, str)
        or not challenge.idempotency_key
    ):
        return None

    expected_key_digest = hashlib.sha256(
        challenge.idempotency_key.encode("utf-8")
    ).hexdigest()
    if challenge.idempotency_digest != expected_key_digest:
        return None
    if challenge.input_digest != payload_digest(challenge.execution_payload):
        return None

    scope = (
        f"{challenge.capability_id}@{challenge.capability_version}:"
        f"{actor.actor_id}:{tenant.business_id}:no-session"
    )
    record = IdempotencyRecord.objects.filter(
        scope=scope,
        key=challenge.idempotency_key,
    ).first()
    if (
        record is None
        or record.completed_at is None
        or record.fingerprint != challenge.input_digest
        or not isinstance(record.result, dict)
        or set(record.result) != {"id", "status"}
        or type(record.result.get("id")) is not int
        or record.result["id"] < 1
        or record.result.get("status") not in _COMPLETED_ORDER_STATUSES
    ):
        return None
    return {"id": record.result["id"], "status": record.result["status"]}


class ConfirmationChallengeAPIView(APIView):
    """Authenticated EatHub confirmation surface; the locator is never authority."""

    permission_classes = [IsAuthenticated]

    def get(self, request, locator: str):
        challenge = _load_challenge(locator)
        actor, tenant = _trusted_context(request=request, challenge=challenge)
        if challenge.expires_at <= timezone.now() and challenge.status != ConfirmationChallenge.Status.CONSUMED:
            return Response(
                {"code": "CONFIRMATION_EXPIRED", "detail": "This confirmation request has expired."},
                status=410,
            )
        if challenge.status == ConfirmationChallenge.Status.CONSUMED:
            response = Response({
                "status": "completed",
                "capability": challenge.capability_id,
                "version": challenge.capability_version,
                "operation": challenge.operation_summary,
                "result": _completed_execution_result(
                    challenge=challenge,
                    actor=actor,
                    tenant=tenant,
                ),
            })
        elif challenge.status in (ConfirmationChallenge.Status.PENDING, ConfirmationChallenge.Status.APPROVED):
            response = Response({
                "status": challenge.status,
                "capability": challenge.capability_id,
                "version": challenge.capability_version,
                "operation": challenge.operation_summary,
                "expires_at": challenge.expires_at,
            })
        else:
            return Response(
                {"code": "CONFIRMATION_UNAVAILABLE", "detail": "This confirmation request is no longer available."},
                status=409,
            )
        response["Cache-Control"] = "no-store"
        response["Referrer-Policy"] = "no-referrer"
        return response

    def post(self, request, locator: str):
        challenge = _load_challenge(locator)
        actor, tenant = _trusted_context(request=request, challenge=challenge)
        try:
            approved = ConfirmationEvidenceService().approve(
                locator=locator,
                authenticated_actor=actor,
                tenant=tenant,
            )
            if (
                approved.capability_id != "orders.update_status"
                or approved.capability_version != "1.0.0"
                or not isinstance(approved.execution_payload, dict)
                or not approved.idempotency_key
            ):
                raise CapabilityError(
                    "CONFIRMATION_EXECUTION_UNSUPPORTED",
                    "This confirmation cannot be executed through this endpoint.",
                )

            context = ExecutionContext(
                actor=actor,
                tenant=tenant,
                channel="mcp_confirmation",
                disclosure_purpose="restaurant_order_management",
                request_id=uuid.uuid4().hex,
                correlation_id=uuid.uuid4().hex,
                idempotency_key=approved.idempotency_key,
            )
            result = DjangoConfirmationExecutor().execute(
                dispatcher=_build_confirmation_dispatcher(),
                locator=locator,
                capability_id=approved.capability_id,
                version=approved.capability_version,
                input_data=approved.execution_payload,
                context=context,
            )
        except CapabilityError as exc:
            status_code = 410 if exc.code == "CONFIRMATION_EXPIRED" else 403 if exc.code == "PERMISSION_DENIED" else 409
            response = Response({"code": exc.code, "detail": exc.message}, status=status_code)
            response["Cache-Control"] = "no-store"
            response["Referrer-Policy"] = "no-referrer"
            return response

        response = Response({
            "status": "completed",
            "capability": approved.capability_id,
            "version": approved.capability_version,
            "result": dict(result.data),
        })
        response["Cache-Control"] = "no-store"
        response["Referrer-Policy"] = "no-referrer"
        return response
