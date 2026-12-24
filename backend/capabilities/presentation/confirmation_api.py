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
from capabilities.models import ConfirmationChallenge
from capabilities.types import (
    ActorContext,
    ActorType,
    CapabilityError,
    ExecutionContext,
    TenantContext,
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
        or challenge.capability_id != "orders.update_status"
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
    from products.capabilities.orders_update_status import (
        build_restaurant_member_order_status_update_registry,
    )

    dispatcher = build_django_capability_dispatcher(
        registry=build_restaurant_member_order_status_update_registry(),
    )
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
