from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [
        ("mcp_oauth_server", "0004_encrypted_signing_key_material"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.AddField(
            model_name="oauthsigningkey",
            name="root_key_version",
            field=models.PositiveSmallIntegerField(default=1, editable=False),
        ),
        migrations.CreateModel(
            name="OAuthSigningKeyRotationAuditEvent",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("action", models.CharField(default="root_key_rotation_completed", max_length=32)),
                ("source_root_key_version", models.PositiveSmallIntegerField()),
                ("target_root_key_version", models.PositiveSmallIntegerField()),
                ("changed_key_count", models.PositiveIntegerField(default=0)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("actor", models.ForeignKey(
                    on_delete=django.db.models.deletion.PROTECT,
                    related_name="mcp_oauth_signing_key_rotation_events",
                    to=settings.AUTH_USER_MODEL,
                )),
            ],
            options={"ordering": ("-created_at", "-pk")},
        ),
    ]
