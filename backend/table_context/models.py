from django.conf import settings
from django.db import models
from django.db.models import Q

from core.models import BaseModel


class Table(BaseModel):
    """A physical restaurant table owned by exactly one business."""

    business = models.ForeignKey(
        "accounts.Business",
        on_delete=models.PROTECT,
        related_name="restaurant_tables",
    )
    label = models.CharField(max_length=80)
    is_active = models.BooleanField(default=True)

    class Meta:
        db_table = "table_context_table"
        ordering = ("business_id", "label", "pk")
        constraints = [
            models.UniqueConstraint(
                fields=("business", "label"),
                name="table_ctx_business_label_uq",
            ),
        ]
        indexes = [
            models.Index(fields=("business", "is_active"), name="table_ctx_business_active_ix"),
        ]

    def __str__(self):
        return f"{self.business_id}:{self.label}"


class TableQrCredential(BaseModel):
    """Stable physical QR credential. Only a keyed digest is persisted."""

    table = models.ForeignKey(
        Table,
        on_delete=models.PROTECT,
        related_name="qr_credentials",
    )
    token_digest = models.CharField(max_length=64, unique=True)
    key_version = models.CharField(max_length=32)
    issued_at = models.DateTimeField()
    revoked_at = models.DateTimeField(null=True, blank=True)
    issued_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="issued_table_qr_credentials",
    )

    class Meta:
        db_table = "table_context_qr_credential"
        constraints = [
            models.UniqueConstraint(
                fields=("table",),
                condition=Q(revoked_at__isnull=True),
                name="table_ctx_one_active_qr_uq",
            ),
        ]
        indexes = [
            models.Index(fields=("table", "revoked_at"), name="table_ctx_qr_table_revoked_ix"),
        ]


class TableSession(BaseModel):
    """Independent per-scan context; never an identity or authorization by itself."""

    qr_credential = models.ForeignKey(
        TableQrCredential,
        on_delete=models.PROTECT,
        related_name="sessions",
    )
    session_token_digest = models.CharField(max_length=64, unique=True, null=True, blank=True)
    session_key_version = models.CharField(max_length=32, null=True, blank=True)
    token_issued_at = models.DateTimeField(null=True, blank=True)
    expires_at = models.DateTimeField()
    revoked_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "table_context_session"
        constraints = [
            models.CheckConstraint(
                condition=(
                    Q(session_token_digest__isnull=True, session_key_version__isnull=True, token_issued_at__isnull=True)
                    | Q(session_token_digest__isnull=False, session_key_version__isnull=False, token_issued_at__isnull=False)
                ),
                name="table_ctx_session_token_state_ck",
            ),
        ]
        indexes = [
            models.Index(fields=("qr_credential", "expires_at"), name="table_ctx_session_qr_exp_ix"),
            models.Index(fields=("qr_credential", "revoked_at"), name="table_ctx_session_qr_rev_ix"),
        ]

    @property
    def table(self):
        # Deriving table through the credential makes cross-table binding impossible.
        return self.qr_credential.table


class TableHandoffCode(BaseModel):
    """One-time short-lived exchange code bound to one TableSession."""

    table_session = models.OneToOneField(
        TableSession,
        on_delete=models.PROTECT,
        related_name="handoff_code",
    )
    code_digest = models.CharField(max_length=64, unique=True)
    key_version = models.CharField(max_length=32)
    expires_at = models.DateTimeField()
    consumed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "table_context_handoff_code"
        indexes = [
            models.Index(fields=("expires_at", "consumed_at"), name="table_ctx_handoff_exp_ix"),
        ]
