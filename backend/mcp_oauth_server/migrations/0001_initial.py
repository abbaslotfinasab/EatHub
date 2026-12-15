import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):
    initial = True

    dependencies = [
        ("accounts", "0018_guard_business_active_state"),
        ("oauth2_provider", "0001_initial"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name="OAuthClient",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("client_id", models.CharField(editable=False, max_length=128, unique=True)),
                ("display_name", models.CharField(max_length=160)),
                ("environment", models.CharField(choices=[("development", "Development"), ("staging", "Staging"), ("production", "Production")], max_length=16)),
                ("status", models.CharField(choices=[("pending", "Pending"), ("active", "Active"), ("disabled", "Disabled"), ("retired", "Retired")], default="pending", max_length=12)),
                ("redirect_uris", models.JSONField(default=list)),
                ("resource_audiences", models.JSONField(default=list)),
                ("allowed_scopes", models.JSONField(default=list)),
                ("require_consent", models.BooleanField(default=True)),
                ("disabled_reason", models.CharField(blank=True, max_length=500)),
                ("retired_at", models.DateTimeField(blank=True, null=True)),
                ("version", models.PositiveIntegerField(default=1)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("business", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name="mcp_oauth_clients", to="accounts.business")),
                ("created_by", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="created_mcp_oauth_clients", to=settings.AUTH_USER_MODEL)),
                ("dot_application", models.OneToOneField(on_delete=django.db.models.deletion.PROTECT, related_name="eathub_client", to="oauth2_provider.application")),
                ("owner", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="owned_mcp_oauth_clients", to=settings.AUTH_USER_MODEL)),
                ("updated_by", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="updated_mcp_oauth_clients", to=settings.AUTH_USER_MODEL)),
            ],
            options={"ordering": ("display_name", "pk")},
        ),
        migrations.CreateModel(
            name="OAuthClientAuditEvent",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("action", models.CharField(max_length=32)),
                ("from_status", models.CharField(blank=True, max_length=12)),
                ("to_status", models.CharField(blank=True, max_length=12)),
                ("details", models.JSONField(default=dict)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("actor", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="mcp_oauth_audit_events", to=settings.AUTH_USER_MODEL)),
                ("client", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="audit_events", to="mcp_oauth_server.oauthclient")),
            ],
            options={"ordering": ("-created_at", "-pk")},
        ),
        migrations.AddConstraint(
            model_name="oauthclient",
            constraint=models.CheckConstraint(condition=models.Q(("version__gte", 1)), name="mcp_oauth_client_version_positive"),
        ),
    ]
