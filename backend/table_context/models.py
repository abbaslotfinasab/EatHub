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
            models.UniqueConstraint(fields=("business", "label"), name="table_ctx_business_label_uq"),
        ]
        indexes = [
            models.Index(fields=("business", "is_active"), name="table_ctx_business_active_ix"),
        ]

    def __str__(self):
        return f"{self.business_id}:{self.label}"


class TableQrCredential(BaseModel):
    """Stable physical QR credential. Only a keyed digest is persisted."""

    table = models.ForeignKey(Table, on_delete=models.PROTECT, related_name="qr_credentials")
    token_digest = models.CharField(max_length=64, unique=True)
    key_version = models.CharField(max_length=32)
    issued_at = models.DateTimeField()
    revoked_at = models.DateTimeField(null=True, blank=True)
    issued_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name="issued_table_qr_credentials",
    )

    class Meta:
        db_table = "table_context_qr_credential"
        constraints = [
            models.UniqueConstraint(fields=("table",), condition=Q(revoked_at__isnull=True), name="table_ctx_one_active_qr_uq"),
        ]
        indexes = [
            models.Index(fields=("table", "revoked_at"), name="table_ctx_qr_table_revoked_ix"),
        ]


class TableSession(BaseModel):
    """Independent per-scan context; never an identity or authorization by itself."""

    qr_credential = models.ForeignKey(TableQrCredential, on_delete=models.PROTECT, related_name="sessions")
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
        return self.qr_credential.table


class TableHandoffCode(BaseModel):
    """One-time short-lived exchange code, optionally bound to a guest PKCE transaction."""

    table_session = models.OneToOneField(TableSession, on_delete=models.PROTECT, related_name="handoff_code")
    code_digest = models.CharField(max_length=64, unique=True)
    key_version = models.CharField(max_length=32)
    expires_at = models.DateTimeField()
    consumed_at = models.DateTimeField(null=True, blank=True)
    oauth_client_id = models.CharField(max_length=128, null=True, blank=True)
    oauth_redirect_uri = models.TextField(null=True, blank=True)
    oauth_code_challenge = models.CharField(max_length=43, null=True, blank=True)
    oauth_bound_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "table_context_handoff_code"
        constraints = [
            models.CheckConstraint(
                condition=(
                    Q(oauth_client_id__isnull=True, oauth_redirect_uri__isnull=True, oauth_code_challenge__isnull=True, oauth_bound_at__isnull=True)
                    | Q(oauth_client_id__isnull=False, oauth_redirect_uri__isnull=False, oauth_code_challenge__isnull=False, oauth_bound_at__isnull=False)
                ),
                name="table_ctx_handoff_oauth_binding_ck",
            ),
        ]
        indexes = [
            models.Index(fields=("expires_at", "consumed_at"), name="table_ctx_handoff_exp_ix"),
        ]



class GuestOAuthAuthorizationTransaction(BaseModel):
    """Short-lived server-side OAuth request; raw state/browser secrets are never stored."""

    state_digest = models.CharField(max_length=64, unique=True)
    browser_binding_digest = models.CharField(max_length=64)
    client_id = models.CharField(max_length=128)
    redirect_uri = models.TextField()
    code_challenge = models.CharField(max_length=43)
    scope = models.CharField(max_length=160)
    resource = models.TextField()
    expires_at = models.DateTimeField()
    approved_at = models.DateTimeField(null=True, blank=True)
    completed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "table_context_guest_oauth_txn"
        indexes = [
            models.Index(fields=("expires_at", "completed_at"), name="table_ctx_guest_txn_exp_ix"),
        ]


class GuestOAuthAuthorizationCode(BaseModel):
    """Opaque one-time OAuth code; only its digest and trusted handoff FK persist."""

    authorization_transaction = models.OneToOneField(
        GuestOAuthAuthorizationTransaction,
        on_delete=models.PROTECT,
        related_name="authorization_code",
    )
    handoff_code = models.OneToOneField(
        TableHandoffCode,
        on_delete=models.PROTECT,
        related_name="guest_oauth_authorization_code",
    )
    code_digest = models.CharField(max_length=64, unique=True)
    code_key_version = models.CharField(max_length=32)
    client_id = models.CharField(max_length=128)
    redirect_uri = models.TextField()
    code_challenge = models.CharField(max_length=43)
    scope = models.CharField(max_length=160)
    resource = models.TextField()
    expires_at = models.DateTimeField()
    consumed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "table_context_guest_oauth_code"
        indexes = [
            models.Index(fields=("expires_at", "consumed_at"), name="table_ctx_guest_code_exp_ix"),
        ]
