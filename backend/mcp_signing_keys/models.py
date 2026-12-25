from __future__ import annotations

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import Q
from django.utils import timezone


class SigningKey(models.Model):
    """EatHub-owned RS256 key metadata; private material is ciphertext only."""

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
    encryption_key_version = models.PositiveSmallIntegerField(editable=False)
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.STAGED)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="created_mcp_signing_keys")
    activated_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, blank=True, related_name="activated_mcp_signing_keys")
    retired_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, blank=True, related_name="retired_mcp_signing_keys")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    activated_at = models.DateTimeField(null=True, blank=True)
    retired_at = models.DateTimeField(null=True, blank=True)
    revoked_at = models.DateTimeField(null=True, blank=True)
    verify_until = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ("-created_at", "-pk")
        permissions = [("manage_signing_keys", "Can manage EatHub MCP signing keys")]
        constraints = [
            models.UniqueConstraint(fields=("status",), condition=Q(status="active"), name="mcp_signing_one_active_key"),
            models.CheckConstraint(condition=Q(encryption_key_version__gte=1), name="mcp_signing_encryption_version_positive"),
        ]

    def clean(self):
        super().clean()
        if self.algorithm != "RS256":
            raise ValidationError({"algorithm": "Only RS256 is supported."})
        if not isinstance(self.public_jwk, dict) or set(self.public_jwk) != {"kty", "use", "alg", "kid", "n", "e"}:
            raise ValidationError({"public_jwk": "Only the exact public RSA JWK fields are accepted."})
        if (self.public_jwk.get("kty"), self.public_jwk.get("use"), self.public_jwk.get("alg"), self.public_jwk.get("kid")) != ("RSA", "sig", "RS256", self.key_id):
            raise ValidationError({"public_jwk": "The public JWK does not match key metadata."})
        if not isinstance(self.encrypted_private_key, str) or not self.encrypted_private_key.startswith("v1:"):
            raise ValidationError({"encrypted_private_key": "Authenticated ciphertext is required."})
        if self.encryption_key_version != 1:
            raise ValidationError({"encryption_key_version": "Unsupported encryption-key version."})
        if self.status == self.Status.ACTIVE and (self.activated_at is None or self.activated_by_id is None):
            raise ValidationError({"activated_at": "An active key requires an activation actor and timestamp."})
        if self.status in {self.Status.RETIRED, self.Status.REVOKED} and self.retired_at is None:
            raise ValidationError({"retired_at": "A retired or revoked key requires a timestamp."})

    def save(self, *args, **kwargs):
        if self.pk:
            previous = type(self).objects.filter(pk=self.pk).values(
                "key_id", "algorithm", "public_jwk", "encrypted_private_key", "encryption_key_version"
            ).first()
            immutable = ("key_id", "algorithm", "public_jwk", "encrypted_private_key", "encryption_key_version")
            if previous and any(previous[field] != getattr(self, field) for field in immutable):
                raise ValidationError("Signing-key identity and cryptographic material are immutable.")
        return super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.key_id} ({self.status})"


class SigningKeyAuditEvent(models.Model):
    key = models.ForeignKey(SigningKey, on_delete=models.PROTECT, related_name="audit_events")
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="mcp_signing_key_audit_events")
    action = models.CharField(max_length=32)
    details = models.JSONField(default=dict)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("-created_at", "-pk")
