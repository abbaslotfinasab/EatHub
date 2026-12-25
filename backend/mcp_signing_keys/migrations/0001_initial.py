import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models
from django.db.models import Q


class Migration(migrations.Migration):
    initial = True
    dependencies = [migrations.swappable_dependency(settings.AUTH_USER_MODEL)]
    operations = [
        migrations.CreateModel(
            name="SigningKey",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("key_id", models.CharField(editable=False, max_length=128, unique=True)),
                ("algorithm", models.CharField(default="RS256", editable=False, max_length=8)),
                ("public_jwk", models.JSONField()),
                ("encrypted_private_key", models.TextField(editable=False)),
                ("encryption_key_version", models.PositiveSmallIntegerField(editable=False)),
                ("status", models.CharField(choices=[("staged", "Staged"), ("active", "Active"), ("verify_only", "Verify only"), ("retired", "Retired"), ("revoked", "Revoked")], default="staged", max_length=16)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("activated_at", models.DateTimeField(blank=True, null=True)),
                ("retired_at", models.DateTimeField(blank=True, null=True)),
                ("revoked_at", models.DateTimeField(blank=True, null=True)),
                ("verify_until", models.DateTimeField(blank=True, null=True)),
                ("activated_by", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name="activated_mcp_signing_keys", to=settings.AUTH_USER_MODEL)),
                ("created_by", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="created_mcp_signing_keys", to=settings.AUTH_USER_MODEL)),
                ("retired_by", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name="retired_mcp_signing_keys", to=settings.AUTH_USER_MODEL)),
            ],
            options={"ordering": ("-created_at", "-pk"), "permissions": [("manage_signing_keys", "Can manage EatHub MCP signing keys")]},
        ),
        migrations.AddConstraint(model_name="signingkey", constraint=models.UniqueConstraint(condition=Q(("status", "active")), fields=("status",), name="mcp_signing_one_active_key")),
        migrations.AddConstraint(model_name="signingkey", constraint=models.CheckConstraint(condition=Q(("encryption_key_version__gte", 1)), name="mcp_signing_encryption_version_positive")),
        migrations.CreateModel(
            name="SigningKeyAuditEvent",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("action", models.CharField(max_length=32)),
                ("details", models.JSONField(default=dict)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("actor", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="mcp_signing_key_audit_events", to=settings.AUTH_USER_MODEL)),
                ("key", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="audit_events", to="mcp_signing_keys.signingkey")),
            ],
            options={"ordering": ("-created_at", "-pk")},
        ),
    ]
