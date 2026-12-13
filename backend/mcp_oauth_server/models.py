from __future__ import annotations

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.utils import timezone


class OAuthClient(models.Model):
    class Status(models.TextChoices):
        PENDING = "pending", "Pending"
        ACTIVE = "active", "Active"
        DISABLED = "disabled", "Disabled"
        RETIRED = "retired", "Retired"

    class Environment(models.TextChoices):
        DEVELOPMENT = "development", "Development"
        STAGING = "staging", "Staging"
        PRODUCTION = "production", "Production"

    # Public clients only in the first implementation. Confidential credentials
    # require a separate reviewed one-time-secret and hashing design.
    id = models.BigAutoField(primary_key=True)
    client_id = models.CharField(max_length=128, unique=True, editable=False)
    display_name = models.CharField(max_length=160)
    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="owned_mcp_oauth_clients",
    )
    business = models.ForeignKey(
        "accounts.Business",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="mcp_oauth_clients",
    )
    environment = models.CharField(max_length=16, choices=Environment.choices)
    status = models.CharField(
        max_length=12, choices=Status.choices, default=Status.PENDING
    )
    redirect_uris = models.JSONField(default=list)
    resource_audiences = models.JSONField(default=list)
    allowed_scopes = models.JSONField(default=list)
    require_consent = models.BooleanField(default=True)
    dot_application = models.OneToOneField(
        "oauth2_provider.Application",
        on_delete=models.PROTECT,
        related_name="eathub_client",
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="created_mcp_oauth_clients",
    )
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="updated_mcp_oauth_clients",
    )
    disabled_reason = models.CharField(max_length=500, blank=True)
    retired_at = models.DateTimeField(null=True, blank=True)
    version = models.PositiveIntegerField(default=1)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("display_name", "pk")
        constraints = [
            models.CheckConstraint(
                condition=models.Q(version__gte=1),
                name="mcp_oauth_client_version_positive",
            ),
        ]

    def clean(self):
        super().clean()
        for field in ("redirect_uris", "resource_audiences", "allowed_scopes"):
            value = getattr(self, field)
            if not isinstance(value, list) or any(
                not isinstance(item, str) or not item or item != item.strip()
                for item in value
            ):
                raise ValidationError({field: "Must be a list of non-empty strings."})
            if len(value) != len(set(value)):
                raise ValidationError({field: "Duplicate values are not allowed."})
        if self.status == self.Status.ACTIVE:
            if not self.redirect_uris or not self.resource_audiences or not self.allowed_scopes:
                raise ValidationError("An active client requires redirects, audiences, and scopes.")
            if not self.require_consent:
                raise ValidationError({"require_consent": "Consent bypass is not supported."})
        if self.status == self.Status.RETIRED and self.retired_at is None:
            self.retired_at = timezone.now()

    def save(self, *args, **kwargs):
        if self.pk:
            previous = type(self).objects.filter(pk=self.pk).values("client_id").first()
            if previous and previous["client_id"] != self.client_id:
                raise ValidationError({"client_id": "OAuth client IDs are immutable."})
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.display_name} ({self.client_id})"


class OAuthClientAuditEvent(models.Model):
    client = models.ForeignKey(
        OAuthClient, on_delete=models.PROTECT, related_name="audit_events"
    )
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="mcp_oauth_audit_events"
    )
    action = models.CharField(max_length=32)
    from_status = models.CharField(max_length=12, blank=True)
    to_status = models.CharField(max_length=12, blank=True)
    details = models.JSONField(default=dict)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("-created_at", "-pk")
