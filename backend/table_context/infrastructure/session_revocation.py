"""Narrow ORM adapters for serialized TableSession revocation."""
from django.db import transaction

from accounts.models import Business
from table_context.domain.ports import _unused if False else TableSessionRecord
from table_context.infrastructure.repositories import _session_record
from table_context.models import TableQrCredential, TableSession


class DjangoQrCredentialRevocationLockRepository:
    """Lock/revalidate the QR child after callers own Business and Table locks."""

    def lock_for_tenant(self, *, business_id: int, table_id: int, credential_id: int):
        row = TableQrCredential.objects.select_for_update(of=("self",)).filter(
            pk=credential_id,
            table_id=table_id,
            table__business_id=business_id,
            revoked_at__isnull=True,
            table__is_active=True,
            table__business__is_active=True,
        ).first()
        if row is None:
            return None
        from table_context.infrastructure.repositories import _credential_record
        return _credential_record(row)


class DjangoTableSessionRevocationRepository:
    """Session locator and locked revoke; callers own all parent locks."""

    def get_for_tenant(self, *, business_id: int, session_id: int):
        row = TableSession.objects.select_related(
            "qr_credential", "qr_credential__table"
        ).filter(
            pk=session_id,
            qr_credential__table__business_id=business_id,
        ).first()
        return _session_record(row) if row else None

    def revoke_locked(
        self, *, business_id: int, session_id: int, credential_id: int,
        revoked_at,
    ) -> bool:
        row = TableSession.objects.select_for_update(of=("self",)).filter(
            pk=session_id,
            qr_credential_id=credential_id,
            qr_credential__table__business_id=business_id,
            revoked_at__isnull=True,
            qr_credential__revoked_at__isnull=True,
            qr_credential__table__is_active=True,
            qr_credential__table__business__is_active=True,
        ).first()
        if row is None:
            return False
        row.revoked_at = revoked_at
        row.updated_at = revoked_at
        row.save(update_fields=("revoked_at", "updated_at"))
        return True
