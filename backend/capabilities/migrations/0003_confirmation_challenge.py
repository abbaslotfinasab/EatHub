# Generated for the durable MCP confirmation challenge lifecycle.
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("capabilities", "0002_audit_event_append_only"),
    ]

    operations = [
        migrations.CreateModel(
            name="ConfirmationChallenge",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("locator_digest", models.CharField(max_length=64, unique=True)),
                ("capability_id", models.CharField(max_length=160)),
                ("capability_version", models.CharField(max_length=32)),
                ("input_digest", models.CharField(max_length=64)),
                ("actor_id", models.CharField(max_length=255)),
                ("business_id", models.CharField(blank=True, max_length=64, null=True)),
                ("table_session_id", models.CharField(blank=True, max_length=255, null=True)),
                ("idempotency_digest", models.CharField(max_length=64)),
                ("operation_summary", models.JSONField()),
                ("status", models.CharField(choices=[("pending", "Pending"), ("approved", "Approved"), ("consumed", "Consumed"), ("expired", "Expired"), ("revoked", "Revoked")], default="pending", max_length=16)),
                ("expires_at", models.DateTimeField()),
                ("approved_at", models.DateTimeField(blank=True, null=True)),
                ("approved_by_actor_id", models.CharField(blank=True, max_length=255, null=True)),
                ("consumed_at", models.DateTimeField(blank=True, null=True)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
            ],
            options={
                "db_table": "capability_confirmation_challenge",
                "indexes": [
                    models.Index(fields=["status", "expires_at"], name="cap_confirm_status_exp_ix"),
                    models.Index(fields=["actor_id", "status"], name="cap_confirm_actor_st_ix"),
                ],
            },
        ),
    ]
