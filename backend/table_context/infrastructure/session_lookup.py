"""Django persistence adapter for signed TableSession reference resolution."""
from table_context.application.session_lookup import ActiveTableSession
from table_context.models import TableSession


class DjangoActiveTableSessionReader:
    """Resolve only fully issued, currently active sessions and their tenant."""

    def resolve_active_by_id(self, *, session_id: int, now):
        row = (
            TableSession.objects.select_related(
                "qr_credential",
                "qr_credential__table",
                "qr_credential__table__business",
            )
            .filter(
                pk=session_id,
                session_token_digest__isnull=False,
                session_key_version__isnull=False,
                token_issued_at__isnull=False,
                revoked_at__isnull=True,
                expires_at__gt=now,
                qr_credential__revoked_at__isnull=True,
                qr_credential__table__is_active=True,
                qr_credential__table__business__is_active=True,
            )
            .first()
        )
        if row is None:
            return None
        return ActiveTableSession(
            business_id=row.qr_credential.table.business_id,
            table_id=row.qr_credential.table_id,
            table_session_id=row.pk,
            expires_at=row.expires_at,
        )
