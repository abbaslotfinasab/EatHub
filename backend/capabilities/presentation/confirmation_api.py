from __future__ import annotations

import hashlib

from django.http import Http404
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from accounts.application.tenant_context import BusinessAccessDeniedError
from accounts.tenant_context import resolve_tenant_context
from capabilities.confirmation import ConfirmationEvidenceService
from capabilities.models import ConfirmationChallenge
from capabilities.types import ActorContext, ActorType, CapabilityError, TenantContext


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
    except BusinessAccessDeniedError as exc:
        raise Http404 from exc
    return (
        ActorContext(
            actor_type=ActorType.RESTAURANT_MEMBER,
            actor_id=str(request.user.pk),
            permissions=frozenset(tenant.permissions),
        ),
        TenantContext(business_id=str(tenant.business_id)),
    )


class ConfirmationChallengeAPIView(APIView):
    """Authenticated EatHub confirmation surface; the locator is never authority."""

    permission_classes = [IsAuthenticated]

    def get(self, request, locator: str):
        challenge = _load_challenge(locator)
        _trusted_context(request=request, challenge=challenge)
        if challenge.expires_at <= __import__("django.utils.timezone", fromlist=["now"]).now():
            return Response(
                {"code": "CONFIRMATION_EXPIRED", "detail": "This confirmation request has expired."},
                status=410,
            )
        if challenge.status != ConfirmationChallenge.Status.PENDING:
            return Response(
                {"code": "CONFIRMATION_UNAVAILABLE", "detail": "This confirmation request is no longer available."},
                status=409,
            )
        response = Response({
            "capability": challenge.capability_id,
            "version": challenge.capability_version,
            "operation": challenge.operation_summary,
            "expires_at": challenge.expires_at,
        })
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
        except CapabilityError as exc:
            status_code = 410 if exc.code == "CONFIRMATION_EXPIRED" else 409
            return Response({"code": exc.code, "detail": exc.message}, status=status_code)
        response = Response({
            "status": approved.status,
            "approved_at": approved.approved_at,
        })
        response["Cache-Control"] = "no-store"
        response["Referrer-Policy"] = "no-referrer"
        return response
