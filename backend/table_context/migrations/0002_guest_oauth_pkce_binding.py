from django.db import migrations, models
from django.db.models import Q


class Migration(migrations.Migration):
    dependencies = [
        ("table_context", "0001_initial"),
    ]

    operations = [
        migrations.AddField(
            model_name="tablehandoffcode",
            name="oauth_client_id",
            field=models.CharField(blank=True, max_length=128, null=True),
        ),
        migrations.AddField(
            model_name="tablehandoffcode",
            name="oauth_redirect_uri",
            field=models.TextField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="tablehandoffcode",
            name="oauth_code_challenge",
            field=models.CharField(blank=True, max_length=43, null=True),
        ),
        migrations.AddField(
            model_name="tablehandoffcode",
            name="oauth_bound_at",
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddConstraint(
            model_name="tablehandoffcode",
            constraint=models.CheckConstraint(
                condition=(
                    Q(oauth_client_id__isnull=True, oauth_redirect_uri__isnull=True, oauth_code_challenge__isnull=True, oauth_bound_at__isnull=True)
                    | Q(oauth_client_id__isnull=False, oauth_redirect_uri__isnull=False, oauth_code_challenge__isnull=False, oauth_bound_at__isnull=False)
                ),
                name="table_ctx_handoff_oauth_binding_ck",
            ),
        ),
    ]
