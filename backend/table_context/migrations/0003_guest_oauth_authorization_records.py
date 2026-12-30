from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [
        ("table_context", "0002_guest_oauth_pkce_binding"),
    ]

    operations = [
        migrations.CreateModel(
            name="GuestOAuthAuthorizationTransaction",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("state_digest", models.CharField(max_length=64, unique=True)),
                ("browser_binding_digest", models.CharField(max_length=64)),
                ("client_id", models.CharField(max_length=128)),
                ("redirect_uri", models.TextField()),
                ("code_challenge", models.CharField(max_length=43)),
                ("scope", models.CharField(max_length=160)),
                ("resource", models.TextField()),
                ("expires_at", models.DateTimeField()),
                ("approved_at", models.DateTimeField(blank=True, null=True)),
                ("completed_at", models.DateTimeField(blank=True, null=True)),
            ],
            options={
                "db_table": "table_context_guest_oauth_txn",
                "indexes": [
                    models.Index(fields=["expires_at", "completed_at"], name="table_ctx_guest_txn_exp_ix"),
                ],
            },
        ),
        migrations.CreateModel(
            name="GuestOAuthAuthorizationCode",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("code_digest", models.CharField(max_length=64, unique=True)),
                ("code_key_version", models.CharField(max_length=32)),
                ("client_id", models.CharField(max_length=128)),
                ("redirect_uri", models.TextField()),
                ("code_challenge", models.CharField(max_length=43)),
                ("scope", models.CharField(max_length=160)),
                ("resource", models.TextField()),
                ("expires_at", models.DateTimeField()),
                ("consumed_at", models.DateTimeField(blank=True, null=True)),
                ("authorization_transaction", models.OneToOneField(
                    on_delete=django.db.models.deletion.PROTECT,
                    related_name="authorization_code",
                    to="table_context.guestoauthauthorizationtransaction",
                )),
                ("handoff_code", models.OneToOneField(
                    on_delete=django.db.models.deletion.PROTECT,
                    related_name="guest_oauth_authorization_code",
                    to="table_context.tablehandoffcode",
                )),
            ],
            options={
                "db_table": "table_context_guest_oauth_code",
                "indexes": [
                    models.Index(fields=["expires_at", "consumed_at"], name="table_ctx_guest_code_exp_ix"),
                ],
            },
        ),
    ]
