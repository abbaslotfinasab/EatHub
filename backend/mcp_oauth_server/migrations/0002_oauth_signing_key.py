import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("mcp_oauth_server", "0001_initial"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name="OAuthSigningKey",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("key_id", models.CharField(editable=False, max_length=128, unique=True)),
                ("algorithm", models.CharField(default="RS256", editable=False, max_length=8)),
                ("public_jwk", models.JSONField()),
                ("secret_reference", models.CharField(editable=False, max_length=512)),
                ("status", models.CharField(choices=[("staged", "Staged"), ("active", "Active"), ("verify_only", "Verify only"), ("retired", "Retired"), ("revoked", "Revoked")], default="staged", max_length=16)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("activated_at", models.DateTimeField(blank=True, null=True)),
                ("retired_at", models.DateTimeField(blank=True, null=True)),
                ("revoked_at", models.DateTimeField(blank=True, null=True)),
                ("activated_by", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name="activated_mcp_oauth_signing_keys", to=settings.AUTH_USER_MODEL)),
                ("created_by", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="created_mcp_oauth_signing_keys", to=settings.AUTH_USER_MODEL)),
                ("retired_by", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name="retired_mcp_oauth_signing_keys", to=settings.AUTH_USER_MODEL)),
            ],
            options={"ordering": ("-created_at", "-pk")},
        ),
        migrations.AddField(
            model_name="oauthsigningkey",
            name="verify_until",
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.CreateModel(
            name="OAuthSigningKeyAuditEvent",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("action", models.CharField(max_length=32)),
                ("details", models.JSONField(default=dict)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("actor", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="mcp_oauth_signing_key_audit_events", to=settings.AUTH_USER_MODEL)),
                ("key", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="audit_events", to="mcp_oauth_server.oauthsigningkey")),
            ],
            options={"ordering": ("-created_at", "-pk")},
        ),
        migrations.AddConstraint(
            model_name="oauthsigningkey",
            constraint=models.UniqueConstraint(condition=models.Q(("status", "active")), fields=("status",), name="mcp_oauth_one_active_signing_key"),
        ),
    ]
