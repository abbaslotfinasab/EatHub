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
        permissions = [("manage_oauth_clients", "Can manage EatHub OAuth clients")]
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



class OAuthSigningKey(models.Model):
    """Signing-key metadata with authenticated private-key ciphertext at rest."""

    class Status(models.TextChoices):
        STAGED = "staged", "Staged"
        ACTIVE = "active", "Active"
        VERIFY_ONLY = "verify_only", "Verify only"
        RETIRED = "retired", "Retired"
        REVOKED = "revoked", "Revoked"

    key_id = models.CharField(max_length=128, unique=True, editable=False)
    algorithm = models.CharField(max_length=8, default="RS256", editable=False)
    public_jwk = models.JSONField()
    encrypted_private_key = models.TextField(editable=False)
    encryption_key_version = models.PositiveSmallIntegerField(default=1, editable=False)
    root_key_version = models.PositiveSmallIntegerField(default=1, editable=False)
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.STAGED)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="created_mcp_oauth_signing_keys",
    )
    activated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="activated_mcp_oauth_signing_keys",
    )
    retired_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="retired_mcp_oauth_signing_keys",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    activated_at = models.DateTimeField(null=True, blank=True)
    retired_at = models.DateTimeField(null=True, blank=True)
    revoked_at = models.DateTimeField(null=True, blank=True)
    verify_until = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ("-created_at", "-pk")
        permissions = [("manage_oauth_signing_keys", "Can manage EatHub OAuth signing keys")]
        constraints = [
            models.UniqueConstraint(
                fields=("status",),
                condition=models.Q(status="active"),
                name="mcp_oauth_one_active_signing_key",
            ),
        ]

    def clean(self):
        super().clean()
        if self.algorithm != "RS256":
            raise ValidationError({"algorithm": "Only RS256 signing keys are supported."})
        if self.status not in {self.Status.REVOKED, self.Status.RETIRED} and (
            not isinstance(self.encrypted_private_key, str) or not self.encrypted_private_key
        ):
            raise ValidationError({"encrypted_private_key": "An authenticated encrypted private key is required."})
        expected_prefix = {1: "v1:", 2: "v2:"}.get(self.encryption_key_version)
        if not (
            self.status == self.Status.REVOKED and self.encrypted_private_key == ""
        ) and (
            expected_prefix is None or not self.encrypted_private_key.startswith(expected_prefix)
        ):
            raise ValidationError({"encryption_key_version": "Ciphertext format version and envelope prefix must match."})
        if self.root_key_version < 1:
            raise ValidationError({"root_key_version": "Root-key version must be positive."})
        if self.encryption_key_version == 1 and self.root_key_version != 1:
            raise ValidationError({"root_key_version": "Legacy v1 ciphertext is pinned to root-key version 1."})
        if not isinstance(self.public_jwk, dict):
            raise ValidationError({"public_jwk": "A public RSA JWK object is required."})
        required = {"kty", "use", "alg", "kid", "n", "e"}
        if set(self.public_jwk) != required:
            raise ValidationError({"public_jwk": "Only the exact public RSA JWK fields are accepted."})
        if (
            self.public_jwk.get("kty") != "RSA"
            or self.public_jwk.get("use") != "sig"
            or self.public_jwk.get("alg") != "RS256"
            or self.public_jwk.get("kid") != self.key_id
            or not isinstance(self.public_jwk.get("n"), str)
            or not isinstance(self.public_jwk.get("e"), str)
        ):
            raise ValidationError({"public_jwk": "The public JWK does not match the key metadata."})
        if self.status == self.Status.ACTIVE and self.activated_at is None:
            raise ValidationError({"activated_at": "An active key must have an activation timestamp."})
        if self.status in {self.Status.RETIRED, self.Status.REVOKED} and self.retired_at is None:
            raise ValidationError({"retired_at": "A retired or revoked key must have a retirement timestamp."})

    def save(self, *args, **kwargs):
        if self.pk:
            previous = type(self).objects.filter(pk=self.pk).values(
                "key_id", "algorithm", "public_jwk", "encrypted_private_key", "encryption_key_version", "root_key_version"
            ).first()
            if previous and any(
                previous[field] != getattr(self, field)
                for field in ("key_id", "algorithm", "public_jwk", "encrypted_private_key", "encryption_key_version", "root_key_version")
            ):
                raise ValidationError("Signing key identity, public material, and encrypted private material are immutable.")
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.key_id} ({self.status})"


class OAuthSigningKeyAuditEvent(models.Model):
    key = models.ForeignKey(
        OAuthSigningKey, on_delete=models.PROTECT, related_name="audit_events"
    )
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="mcp_oauth_signing_key_audit_events",
    )
    action = models.CharField(max_length=32)
    details = models.JSONField(default=dict)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("-created_at", "-pk")


class OAuthSigningKeyRotationAuditEvent(models.Model):
    """Run-level, secret-free audit record for an atomic root-key re-encryption."""

    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="mcp_oauth_signing_key_rotation_events",
    )
    action = models.CharField(max_length=32, default="root_key_rotation_completed")
    source_root_key_version = models.PositiveSmallIntegerField()
    target_root_key_version = models.PositiveSmallIntegerField()
    changed_key_count = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("-created_at", "-pk")
