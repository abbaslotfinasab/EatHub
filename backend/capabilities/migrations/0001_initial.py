from django.db import migrations, models


class Migration(migrations.Migration):
    initial = True

    dependencies = []

    operations = [
        migrations.CreateModel(
            name="AuditEvent",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("capability_id", models.CharField(max_length=160)),
                ("capability_version", models.CharField(max_length=32)),
                ("actor_type", models.CharField(max_length=40)),
                ("actor_id", models.CharField(blank=True, max_length=255, null=True)),
                ("business_id", models.CharField(blank=True, max_length=64, null=True)),
                ("channel", models.CharField(max_length=40)),
                ("request_id", models.CharField(max_length=128)),
                ("correlation_id", models.CharField(max_length=128)),
                ("outcome", models.CharField(max_length=24)),
                ("occurred_at", models.DateTimeField()),
            ],
            options={
                "db_table": "capability_audit_event",
                "ordering": ("occurred_at", "pk"),
            },
        ),
        migrations.CreateModel(
            name="IdempotencyRecord",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("scope", models.CharField(max_length=512)),
                ("key", models.CharField(max_length=255)),
                ("fingerprint", models.CharField(max_length=64)),
                ("result", models.JSONField(blank=True, null=True)),
                ("completed_at", models.DateTimeField(blank=True, null=True)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
            ],
            options={
                "db_table": "capability_idempotency_record",
            },
        ),
        migrations.AddConstraint(
            model_name="idempotencyrecord",
            constraint=models.UniqueConstraint(fields=("scope", "key"), name="cap_idem_scope_key_uq"),
        ),
        migrations.AddIndex(
            model_name="auditevent",
            index=models.Index(fields=["business_id", "occurred_at"], name="cap_audit_biz_time_ix"),
        ),
        migrations.AddIndex(
            model_name="auditevent",
            index=models.Index(fields=["correlation_id"], name="cap_audit_corr_ix"),
        ),
        migrations.AddIndex(
            model_name="idempotencyrecord",
            index=models.Index(fields=["created_at"], name="cap_idem_created_ix"),
        ),
    ]
