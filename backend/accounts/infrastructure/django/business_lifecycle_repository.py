"""Django persistence adapter for the Business lifecycle boundary."""

from django.db import transaction
from django.utils import timezone

from accounts.models import Business
from table_context.models import Table, TableQrCredential, TableSession


class DjangoBusinessLifecycleRepository:
    @transaction.atomic
    def deactivate(self, *, business_id: int) -> bool:
        # Business is the tenant root. All supported Table/QR/Session lifecycle
        # writers acquire this same lock before touching descendants.
        business = Business.objects.select_for_update(of=("self",)).filter(
            pk=business_id, is_active=True
        ).first()
        if business is None:
            return False

        now = timezone.now()
        table_ids = list(
            Table.objects.select_for_update(of=("self",))
            .filter(business_id=business_id)
            .order_by("pk").values_list("pk", flat=True)
        )
        credential_ids = list(
            TableQrCredential.objects.select_for_update(of=("self",))
            .filter(table_id__in=table_ids, revoked_at__isnull=True)
            .order_by("pk").values_list("pk", flat=True)
        )
        list(
            TableSession.objects.select_for_update(of=("self",))
            .filter(qr_credential_id__in=credential_ids, revoked_at__isnull=True)
            .order_by("pk").values_list("pk", flat=True)
        )

        # Revoke credentials before marking the tenant inactive, all within
        # this transaction. Re-activation is deliberately not exposed here.
        TableSession.objects.filter(
            qr_credential_id__in=credential_ids, revoked_at__isnull=True
        ).update(revoked_at=now, updated_at=now)
        TableQrCredential.objects.filter(
            pk__in=credential_ids, revoked_at__isnull=True
        ).update(revoked_at=now, updated_at=now)
        Table.objects.filter(pk__in=table_ids, is_active=True).update(
            is_active=False, updated_at=now
        )
        business.is_active = False
        business.save(update_fields=("is_active", "updated_at"))
        return True
