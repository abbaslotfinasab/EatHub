from __future__ import annotations

from django.core.exceptions import ValidationError
from django.db import models


class AppendOnlyQuerySet(models.QuerySet):
    def update(self, **kwargs):
        raise ValidationError("Audit events are append-only.")

    def delete(self):
        raise ValidationError("Audit events are retained for audit.")


class AuditEvent(models.Model):
    """Durable, tenant-attributed capability invocation audit record.

    Identity values are snapshots rather than foreign keys so records survive
    account lifecycle changes and can represent external principals.
    """

    capability_id = models.CharField(max_length=160)
    capability_version = models.CharField(max_length=32)
    actor_type = models.CharField(max_length=40)
    actor_id = models.CharField(max_length=255, null=True, blank=True)
    business_id = models.CharField(max_length=64, null=True, blank=True)
    channel = models.CharField(max_length=40)
    request_id = models.CharField(max_length=128)
    correlation_id = models.CharField(max_length=128)
    outcome = models.CharField(max_length=24)
    occurred_at = models.DateTimeField()

    objects = AppendOnlyQuerySet.as_manager()

    class Meta:
        db_table = "capability_audit_event"
        ordering = ("occurred_at", "pk")
        indexes = [
            models.Index(
                fields=("business_id", "occurred_at"),
                name="cap_audit_biz_time_ix",
            ),
            models.Index(
                fields=("correlation_id",),
                name="cap_audit_corr_ix",
            ),
        ]

    def save(self, *args, **kwargs):
        if self.pk:
            raise ValidationError("Audit events are append-only.")
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError("Audit events are retained for audit.")


class IdempotencyRecord(models.Model):
    """Transactionally persisted result for one scoped capability invocation."""

    scope = models.CharField(max_length=512)
    key = models.CharField(max_length=255)
    fingerprint = models.CharField(max_length=64)
    result = models.JSONField(null=True, blank=True)
    completed_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "capability_idempotency_record"
        constraints = [
            models.UniqueConstraint(
                fields=("scope", "key"),
                name="cap_idem_scope_key_uq",
            ),
        ]
        indexes = [
            models.Index(
                fields=("created_at",),
                name="cap_idem_created_ix",
            ),
        ]


class ConfirmationChallenge(models.Model):
    """Durable one-operation confirmation challenge; locator is never authority."""

    class Status(models.TextChoices):
        PENDING = "pending", "Pending"
        APPROVED = "approved", "Approved"
        CONSUMED = "consumed", "Consumed"
        EXPIRED = "expired", "Expired"
        REVOKED = "revoked", "Revoked"

    locator_digest = models.CharField(max_length=64, unique=True)
    capability_id = models.CharField(max_length=160)
    capability_version = models.CharField(max_length=32)
    input_digest = models.CharField(max_length=64)
    actor_id = models.CharField(max_length=255)
    business_id = models.CharField(max_length=64, null=True, blank=True)
    table_session_id = models.CharField(max_length=255, null=True, blank=True)
    idempotency_digest = models.CharField(max_length=64)
    # Internal deduplication key; never returned to MCP or browser clients.
    idempotency_key = models.CharField(max_length=128, blank=True, default="")
    # Only capability-specific allowlisted payloads may populate this field.
    execution_payload = models.JSONField(null=True, blank=True)
    # Server-resolved state snapshot bound to selected high-risk operations.
    execution_context = models.JSONField(null=True, blank=True)
    operation_summary = models.JSONField()
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.PENDING)
    expires_at = models.DateTimeField()
    approved_at = models.DateTimeField(null=True, blank=True)
    approved_by_actor_id = models.CharField(max_length=255, null=True, blank=True)
    consumed_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "capability_confirmation_challenge"
        indexes = [
            models.Index(fields=("status", "expires_at"), name="cap_confirm_status_exp_ix"),
            models.Index(fields=("actor_id", "status"), name="cap_confirm_actor_st_ix"),
        ]
