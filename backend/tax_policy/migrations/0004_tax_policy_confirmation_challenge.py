import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models
from django.db.models import Q


class Migration(migrations.Migration):
    dependencies = [
        ("tax_policy", "0003_published_interval_guard"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name="TaxPolicyConfirmationChallenge",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("action", models.CharField(choices=[("publish", "Publish"), ("retire", "Retire")], max_length=12)),
                ("expected_revision", models.PositiveIntegerField()),
                ("expected_digest", models.CharField(max_length=64)),
                ("challenge_digest", models.CharField(max_length=64, unique=True)),
                ("idempotency_key_digest", models.CharField(max_length=64)),
                ("requested_effective_to", models.DateTimeField(blank=True, null=True)),
                ("expires_at", models.DateTimeField()),
                ("consumed_at", models.DateTimeField(blank=True, null=True)),
                ("result", models.JSONField(blank=True, null=True)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("actor", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="tax_policy_confirmation_challenges", to=settings.AUTH_USER_MODEL)),
                ("business", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="tax_policy_confirmation_challenges", to="accounts.business")),
                ("policy_version", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="confirmation_challenges", to="tax_policy.taxpolicyversion")),
            ],
            options={"db_table": "tax_policy_confirmation_challenge"},
        ),
        migrations.AddConstraint(
            model_name="taxpolicyconfirmationchallenge",
            constraint=models.UniqueConstraint(fields=("business", "actor", "action", "idempotency_key_digest"), name="tax_policy_challenge_idem_uq"),
        ),
        migrations.AddConstraint(
            model_name="taxpolicyconfirmationchallenge",
            constraint=models.CheckConstraint(condition=Q(("expected_revision__gte", 1)), name="tax_policy_challenge_revision_ck"),
        ),
        migrations.AddConstraint(
            model_name="taxpolicyconfirmationchallenge",
            constraint=models.CheckConstraint(condition=Q(("action", "publish"), ("requested_effective_to__isnull", True)) | Q(("action", "retire"), ("requested_effective_to__isnull", False)), name="tax_policy_challenge_action_interval_ck"),
        ),
        migrations.AddConstraint(
            model_name="taxpolicyconfirmationchallenge",
            constraint=models.CheckConstraint(condition=Q(("consumed_at__isnull", True), ("result__isnull", True)) | Q(("consumed_at__isnull", False), ("result__isnull", False)), name="tax_policy_challenge_consumption_ck"),
        ),
        migrations.AddIndex(
            model_name="taxpolicyconfirmationchallenge",
            index=models.Index(fields=["business", "expires_at"], name="tax_policy_challenge_expiry_ix"),
        ),
    ]
