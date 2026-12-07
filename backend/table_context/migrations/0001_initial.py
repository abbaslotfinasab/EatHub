import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models
from django.db.models import Q


class Migration(migrations.Migration):
    initial = True

    dependencies = [
        ("accounts", "0008_remove_business_qr_code"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name="Table",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("label", models.CharField(max_length=80)),
                ("is_active", models.BooleanField(default=True)),
                ("business", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="restaurant_tables", to="accounts.business")),
            ],
            options={
                "db_table": "table_context_table",
                "ordering": ("business_id", "label", "pk"),
            },
        ),
        migrations.CreateModel(
            name="TableQrCredential",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("token_digest", models.CharField(max_length=64, unique=True)),
                ("key_version", models.CharField(max_length=32)),
                ("issued_at", models.DateTimeField()),
                ("revoked_at", models.DateTimeField(blank=True, null=True)),
                ("issued_by", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="issued_table_qr_credentials", to=settings.AUTH_USER_MODEL)),
                ("table", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="qr_credentials", to="table_context.table")),
            ],
            options={
                "db_table": "table_context_qr_credential",
            },
        ),
        migrations.CreateModel(
            name="TableSession",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("session_token_digest", models.CharField(blank=True, max_length=64, null=True, unique=True)),
                ("session_key_version", models.CharField(blank=True, max_length=32, null=True)),
                ("token_issued_at", models.DateTimeField(blank=True, null=True)),
                ("expires_at", models.DateTimeField()),
                ("revoked_at", models.DateTimeField(blank=True, null=True)),
                ("qr_credential", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="sessions", to="table_context.tableqrcredential")),
            ],
            options={
                "db_table": "table_context_session",
            },
        ),
        migrations.CreateModel(
            name="TableHandoffCode",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("code_digest", models.CharField(max_length=64, unique=True)),
                ("key_version", models.CharField(max_length=32)),
                ("expires_at", models.DateTimeField()),
                ("consumed_at", models.DateTimeField(blank=True, null=True)),
                ("table_session", models.OneToOneField(on_delete=django.db.models.deletion.PROTECT, related_name="handoff_code", to="table_context.tablesession")),
            ],
            options={
                "db_table": "table_context_handoff_code",
            },
        ),
        migrations.AddConstraint(
            model_name="table",
            constraint=models.UniqueConstraint(fields=("business", "label"), name="table_ctx_business_label_uq"),
        ),
        migrations.AddIndex(
            model_name="table",
            index=models.Index(fields=["business", "is_active"], name="table_ctx_business_active_ix"),
        ),
        migrations.AddConstraint(
            model_name="tableqrcredential",
            constraint=models.UniqueConstraint(condition=Q(("revoked_at__isnull", True)), fields=("table",), name="table_ctx_one_active_qr_uq"),
        ),
        migrations.AddIndex(
            model_name="tableqrcredential",
            index=models.Index(fields=["table", "revoked_at"], name="table_ctx_qr_table_revoked_ix"),
        ),
        migrations.AddConstraint(
            model_name="tablesession",
            constraint=models.CheckConstraint(
                condition=(
                    Q(("session_token_digest__isnull", True), ("session_key_version__isnull", True), ("token_issued_at__isnull", True))
                    | Q(("session_token_digest__isnull", False), ("session_key_version__isnull", False), ("token_issued_at__isnull", False))
                ),
                name="table_ctx_session_token_state_ck",
            ),
        ),
        migrations.AddIndex(
            model_name="tablesession",
            index=models.Index(fields=["qr_credential", "expires_at"], name="table_ctx_session_qr_exp_ix"),
        ),
        migrations.AddIndex(
            model_name="tablesession",
            index=models.Index(fields=["qr_credential", "revoked_at"], name="table_ctx_session_qr_rev_ix"),
        ),
        migrations.AddIndex(
            model_name="tablehandoffcode",
            index=models.Index(fields=["expires_at", "consumed_at"], name="table_ctx_handoff_exp_ix"),
        ),
    ]
