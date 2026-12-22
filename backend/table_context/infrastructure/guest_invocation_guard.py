"""Lock and revalidate guest TableSession state for bounded DB-only handlers.

This guard is intentionally narrow: it protects bounded TableSession reads and
explicitly opted-in database-only writes for anonymous or linked customers. Do not
run network calls, LLM calls, POS/payment integrations, or queue publishing inside
the callback. External effects require an outbox and post-commit flow.
"""
from __future__ import annotations

from collections.abc import Callable
from typing import TypeVar

from django.db import transaction
from django.utils import timezone

from accounts.models import Business
from capabilities.types import ActorType, ExecutionContext
from table_context.models import Table, TableQrCredential, TableSession

T = TypeVar("T")


class GuestTableSessionInvocationDenied(PermissionError):
    """Generic denial when a guest's trusted table context is no longer active."""


class DjangoGuestTableSessionInvocationGuard:
    """Hold canonical Business → Table → QR → Session locks through a handler."""

    def execute(self, *, context: ExecutionContext, operation: Callable[[], T]) -> T:
        actor_type = context.actor.actor_type
        if actor_type not in {ActorType.ANONYMOUS_CUSTOMER, ActorType.CUSTOMER}:
            raise GuestTableSessionInvocationDenied("The guest table context is unavailable.")

        business_id = self._positive_id(context.tenant.business_id)
        session_id = self._positive_id(context.tenant.table_session_id)
        actor_id = context.actor.actor_id
        actor_binding_valid = (
            actor_type == ActorType.ANONYMOUS_CUSTOMER
            and actor_id == f"table-session:{session_id}"
        ) or (
            actor_type == ActorType.CUSTOMER
            and isinstance(actor_id, str)
            and bool(actor_id.strip())
        )
        if business_id is None or session_id is None or not actor_binding_valid:
            raise GuestTableSessionInvocationDenied("The guest table context is unavailable.")

        with transaction.atomic():
            # Unlocked locator only. All authority is re-established under the
            # canonical parent-to-child lock order below.
            locator = (
                TableSession.objects.filter(pk=session_id)
                .values("qr_credential_id", "qr_credential__table_id",
                        "qr_credential__table__business_id")
                .first()
            )
            if locator is None or locator["qr_credential__table__business_id"] != business_id:
                raise GuestTableSessionInvocationDenied("The guest table context is unavailable.")

            credential_id = locator["qr_credential_id"]
            table_id = locator["qr_credential__table_id"]

            business = Business.objects.select_for_update(of=("self",)).filter(
                pk=business_id, is_active=True,
            ).first()
            if business is None:
                raise GuestTableSessionInvocationDenied("The guest table context is unavailable.")

            table = Table.objects.select_for_update(of=("self",)).filter(
                pk=table_id, business_id=business_id, is_active=True,
            ).first()
            if table is None:
                raise GuestTableSessionInvocationDenied("The guest table context is unavailable.")

            credential = TableQrCredential.objects.select_for_update(of=("self",)).filter(
                pk=credential_id, table_id=table_id, revoked_at__isnull=True,
            ).first()
            if credential is None:
                raise GuestTableSessionInvocationDenied("The guest table context is unavailable.")

            # Evaluate expiry only after lock acquisition; a long lock wait must
            # not let a session that expired while waiting enter the handler.
            now = timezone.now()
            session = TableSession.objects.select_for_update(of=("self",)).filter(
                pk=session_id,
                qr_credential_id=credential_id,
                session_token_digest__isnull=False,
                session_key_version__isnull=False,
                token_issued_at__isnull=False,
                revoked_at__isnull=True,
                expires_at__gt=now,
            ).first()
            if session is None:
                raise GuestTableSessionInvocationDenied("The guest table context is unavailable.")

            # Callback is required to be a bounded, DB-only handler. All four
            # lifecycle locks remain held until it returns or raises.
            return operation()

    @staticmethod
    def _positive_id(value: str | None) -> int | None:
        if (
            not isinstance(value, str)
            or not value.isascii()
            or not value.isdecimal()
            or value.startswith("0")
            or len(value) > 19
        ):
            return None
        parsed = int(value)
        return parsed if 0 < parsed <= 9223372036854775807 else None
