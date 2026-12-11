"""Django ORM adapters for the framework-independent table-context ports.

All tenant-owned resource operations are scoped by business_id. The only
unscoped lookups are opaque QR, handoff, and session digest bootstrap lookups.
"""
from django.db import transaction

from table_context.domain.ports import (
    HandoffRecord, QrCredentialRecord, TableRecord, TableSessionRecord,
)
from accounts.models import Business
from table_context.models import Table, TableHandoffCode, TableQrCredential, TableSession


def _table_record(row):
    return TableRecord(row.pk, row.business_id, row.label, row.is_active, row.business.is_active)


def _credential_record(row):
    return QrCredentialRecord(
        row.pk, row.table.business_id, row.table_id, row.token_digest,
        row.key_version, row.issued_at, row.revoked_at,
    )


def _session_record(row):
    return TableSessionRecord(
        row.pk, row.qr_credential.table.business_id, row.qr_credential.table_id,
        row.qr_credential_id, row.session_token_digest, row.session_key_version,
        row.expires_at, row.revoked_at,
    )


def _handoff_record(row):
    return HandoffRecord(
        row.pk, row.table_session.qr_credential.table.business_id,
        row.table_session_id, row.code_digest, row.key_version,
        row.expires_at, row.consumed_at,
    )


class DjangoTableRepository:
    def get_for_tenant(self, *, business_id, table_id):
        row = Table.objects.select_related("business").filter(
            pk=table_id, business_id=business_id
        ).first()
        return _table_record(row) if row else None

    def lock_for_tenant(self, *, business_id, table_id):
        # Every table lifecycle writer starts at the tenant root. Lock only the
        # requested row at each step so JOIN lock expansion cannot invert order.
        business = Business.objects.select_for_update(of=("self",)).filter(
            pk=business_id, is_active=True
        ).first()
        if business is None:
            return None
        row = Table.objects.select_for_update(of=("self",)).select_related("business").filter(
            pk=table_id, business_id=business_id, is_active=True,
            business__is_active=True,
        ).first()
        return _table_record(row) if row else None

    def set_active(self, *, business_id, table_id, is_active):
        return Table.objects.filter(
            pk=table_id, business_id=business_id
        ).update(is_active=is_active)


class DjangoQrCredentialRepository:
    def resolve_active_by_digest(self, *, token_digest):
        row = TableQrCredential.objects.select_related("table", "table__business").filter(
            token_digest=token_digest, revoked_at__isnull=True,
            table__is_active=True, table__business__is_active=True,
        ).first()
        return _credential_record(row) if row else None

    def get_for_tenant(self, *, business_id, credential_id):
        # Locator only: callers must lock Business → Table before mutation,
        # then re-read this credential under its own row lock.
        row = TableQrCredential.objects.select_related("table").filter(
            pk=credential_id, table__business_id=business_id,
        ).first()
        return _credential_record(row) if row else None

    def get_active_by_digest(self, *, business_id, token_digest):
        row = TableQrCredential.objects.select_related("table", "table__business").filter(
            token_digest=token_digest, table__business_id=business_id,
            revoked_at__isnull=True, table__is_active=True,
            table__business__is_active=True,
        ).first()
        return _credential_record(row) if row else None

    def lock_active_for_tenant(
        self, *, business_id, table_id, credential_id, token_digest
    ):
        # Caller must already hold Business → Table locks. This locks only the
        # exact QR row and revalidates the full parent chain and original digest.
        row = TableQrCredential.objects.select_for_update(of=("self",)).filter(
            pk=credential_id,
            token_digest=token_digest,
            table_id=table_id,
            table__business_id=business_id,
            revoked_at__isnull=True,
            table__is_active=True,
            table__business__is_active=True,
        ).first()
        return _credential_record(row) if row else None

    def revoke_active_for_table(self, *, business_id, table_id, revoked_at):
        return TableQrCredential.objects.filter(
            table_id=table_id, table__business_id=business_id,
            revoked_at__isnull=True,
        ).update(revoked_at=revoked_at, updated_at=revoked_at)

    def create(self, *, business_id, table_id, token_digest, key_version, issued_at, actor_id):
        table = Table.objects.filter(
            pk=table_id, business_id=business_id, is_active=True,
            business__is_active=True,
        ).first()
        if table is None:
            return None
        row = TableQrCredential.objects.create(
            table=table, token_digest=token_digest, key_version=key_version,
            issued_at=issued_at, issued_by_id=actor_id,
        )
        return _credential_record(row)

    def revoke(self, *, business_id, credential_id, revoked_at):
        # Caller owns Business and Table locks. Lock the child explicitly and
        # revalidate ownership/activity before changing its state.
        row = TableQrCredential.objects.select_for_update(of=("self",)).filter(
            pk=credential_id,
            table__business_id=business_id,
            revoked_at__isnull=True,
            table__is_active=True,
            table__business__is_active=True,
        ).first()
        if row is None:
            return False
        row.revoked_at = revoked_at
        row.updated_at = revoked_at
        row.save(update_fields=("revoked_at", "updated_at"))
        return True


class DjangoTableSessionRepository:
    def create(self, *, business_id, credential_id, expires_at):
        credential = TableQrCredential.objects.select_related("table", "table__business").filter(
            pk=credential_id, table__business_id=business_id,
            revoked_at__isnull=True, table__is_active=True,
            table__business__is_active=True,
        ).first()
        if credential is None:
            return None
        row = TableSession.objects.create(qr_credential=credential, expires_at=expires_at)
        return _session_record(row)

    def get_active_by_digest(self, *, business_id, token_digest, now):
        filters = {
            "session_token_digest": token_digest,
            "revoked_at__isnull": True,
            "expires_at__gt": now,
            "qr_credential__revoked_at__isnull": True,
            "qr_credential__table__is_active": True,
            "qr_credential__table__business__is_active": True,
        }
        if business_id is not None:
            filters["qr_credential__table__business_id"] = business_id
        row = TableSession.objects.select_related(
            "qr_credential", "qr_credential__table", "qr_credential__table__business"
        ).filter(**filters).first()
        return _session_record(row) if row else None

    def get_for_tenant(self, *, business_id, session_id):
        row = TableSession.objects.select_related(
            "qr_credential", "qr_credential__table"
        ).filter(
            pk=session_id,
            qr_credential__table__business_id=business_id,
        ).first()
        return _session_record(row) if row else None

    def lock_unissued_active_for_tenant(
        self, *, business_id, table_id, credential_id, session_id, now
    ):
        row = TableSession.objects.select_for_update(of=("self",)).select_related(
            "qr_credential", "qr_credential__table", "qr_credential__table__business"
        ).filter(
            pk=session_id,
            qr_credential_id=credential_id,
            qr_credential__table_id=table_id,
            qr_credential__table__business_id=business_id,
            session_token_digest__isnull=True,
            revoked_at__isnull=True,
            expires_at__gt=now,
            qr_credential__revoked_at__isnull=True,
            qr_credential__table__is_active=True,
            qr_credential__table__business__is_active=True,
        ).first()
        return _session_record(row) if row else None

    def issue_token(self, *, business_id, session_id, token_digest, key_version, issued_at):
        row = TableSession.objects.select_for_update(of=("self",)).select_related(
            "qr_credential", "qr_credential__table", "qr_credential__table__business"
        ).filter(
            pk=session_id,
            qr_credential__table__business_id=business_id,
            session_token_digest__isnull=True,
            revoked_at__isnull=True,
            expires_at__gt=issued_at,
            qr_credential__revoked_at__isnull=True,
            qr_credential__table__is_active=True,
            qr_credential__table__business__is_active=True,
        ).first()
        if row is None:
            return None
        row.session_token_digest = token_digest
        row.session_key_version = key_version
        row.token_issued_at = issued_at
        row.save(update_fields=(
            "session_token_digest", "session_key_version", "token_issued_at", "updated_at"
        ))
        return _session_record(row)

    def revoke(self, *, business_id, session_id, revoked_at):
        updated = TableSession.objects.filter(
            pk=session_id, qr_credential__table__business_id=business_id,
            revoked_at__isnull=True,
        ).update(revoked_at=revoked_at, updated_at=revoked_at)
        return updated == 1

    def revoke_for_table(self, *, business_id, table_id, revoked_at):
        return TableSession.objects.filter(
            qr_credential__table_id=table_id,
            qr_credential__table__business_id=business_id,
            revoked_at__isnull=True,
        ).update(revoked_at=revoked_at, updated_at=revoked_at)


class DjangoHandoffRepository:
    def get_unconsumed_by_digest(self, *, code_digests, now):
        row = TableHandoffCode.objects.select_related(
            "table_session", "table_session__qr_credential",
            "table_session__qr_credential__table",
        ).filter(
            code_digest__in=code_digests,
            consumed_at__isnull=True,
            expires_at__gt=now,
        ).first()
        return _handoff_record(row) if row else None

    def resolve_unconsumed_by_digest(self, *, code_digests, now):
        row = TableHandoffCode.objects.select_related(
            "table_session", "table_session__qr_credential",
            "table_session__qr_credential__table",
        ).filter(
            code_digest__in=code_digests, consumed_at__isnull=True,
            expires_at__gt=now, table_session__revoked_at__isnull=True,
            table_session__expires_at__gt=now,
            table_session__qr_credential__revoked_at__isnull=True,
            table_session__qr_credential__table__is_active=True,
            table_session__qr_credential__table__business__is_active=True,
        ).first()
        return _handoff_record(row) if row else None

    def create(self, *, business_id, session_id, code_digest, key_version, created_at, expires_at):
        session = TableSession.objects.filter(
            pk=session_id, qr_credential__table__business_id=business_id,
            revoked_at__isnull=True, expires_at__gt=created_at,
            qr_credential__revoked_at__isnull=True,
            qr_credential__table__is_active=True,
            qr_credential__table__business__is_active=True,
        ).first()
        if session is None:
            return None
        row = TableHandoffCode.objects.create(
            table_session=session, code_digest=code_digest,
            key_version=key_version, expires_at=expires_at,
        )
        return _handoff_record(row)

    def consume_locked(
        self, *, business_id, session_id, handoff_id, code_digests, now
    ):
        row = TableHandoffCode.objects.select_for_update(of=("self",)).select_related(
            "table_session", "table_session__qr_credential",
            "table_session__qr_credential__table",
        ).filter(
            pk=handoff_id,
            code_digest__in=code_digests,
            table_session_id=session_id,
            table_session__qr_credential__table__business_id=business_id,
            consumed_at__isnull=True,
            expires_at__gt=now,
            table_session__revoked_at__isnull=True,
            table_session__expires_at__gt=now,
            table_session__session_token_digest__isnull=True,
            table_session__qr_credential__revoked_at__isnull=True,
            table_session__qr_credential__table__is_active=True,
            table_session__qr_credential__table__business__is_active=True,
        ).first()
        if row is None:
            return None
        row.consumed_at = now
        row.save(update_fields=("consumed_at", "updated_at"))
        return _handoff_record(row)



class DjangoUnitOfWork:
    """Django transaction boundary shared by all repositories."""

    def __enter__(self):
        self._atomic = transaction.atomic()
        self._atomic.__enter__()
        return self

    def __exit__(self, exc_type, exc_value, traceback):
        return self._atomic.__exit__(exc_type, exc_value, traceback)
