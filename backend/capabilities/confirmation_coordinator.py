"""Canonical coordinator for creating EatHub-owned confirmation challenges.

This module deliberately supports one reviewed capability contract first.
Transport adapters call it only after OAuth identity, live membership, schema
validation and OAuth scope checks have completed.
"""
from __future__ import annotations

from urllib.parse import quote, urlsplit

from capabilities.confirmation import ConfirmationEvidenceService
from capabilities.types import (
    ActorType,
    CapabilityError,
    Effect,
    ExecutionContext,
    payload_digest,
)


class ConfirmationCoordinator:
    """Create a durable challenge and return a same-origin EatHub confirmation URL."""

    def __init__(
        self,
        *,
        public_base_url: str,
        evidence_service: ConfirmationEvidenceService | None = None,
    ) -> None:
        parsed = urlsplit(public_base_url)
        if (
            parsed.scheme != "https"
            or not parsed.netloc
            or parsed.username is not None
            or parsed.password is not None
            or parsed.query
            or parsed.fragment
        ):
            raise ValueError("A trusted HTTPS EatHub public base URL is required.")
        self._base_url = public_base_url.rstrip("/")
        self._evidence_service = evidence_service or ConfirmationEvidenceService()

    def create_pending_confirmation(
        self,
        *,
        capability_id: str,
        version: str,
        input_data,
        context: ExecutionContext,
        effect: Effect,
    ) -> dict:
        if effect != Effect.WRITE:
            raise CapabilityError(
                "CONFIRMATION_NOT_APPLICABLE",
                "Only write operations can request explicit confirmation.",
            )
        if (
            context.channel != "mcp"
            or context.actor.actor_type != ActorType.RESTAURANT_MEMBER
            or not context.actor.actor_id
            or not context.tenant.business_id
            or context.tenant.table_session_id is not None
        ):
            raise CapabilityError(
                "CONFIRMATION_CONTEXT_INVALID",
                "This confirmation requires a verified restaurant-member context.",
            )

        digest = payload_digest(input_data)
        locator, challenge = self._evidence_service.issue(
            capability_id=capability_id,
            version=version,
            input_digest=digest,
            execution_payload=dict(input_data),
            actor=context.actor,
            tenant=context.tenant,
        )
        return {
            "status": "confirmation_required",
            "capability": challenge.capability_id,
            "version": challenge.capability_version,
            "operation": challenge.operation_summary,
            "confirmation_url": f"{self._base_url}/confirm/{quote(locator, safe='')}",
            "expires_at": challenge.expires_at.isoformat(),
        }
