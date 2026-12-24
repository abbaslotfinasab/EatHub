from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("capabilities", "0003_confirmation_challenge"),
    ]

    operations = [
        migrations.AddField(
            model_name="confirmationchallenge",
            name="idempotency_key",
            field=models.CharField(blank=True, default="", max_length=128),
        ),
        migrations.AddField(
            model_name="confirmationchallenge",
            name="execution_payload",
            field=models.JSONField(blank=True, null=True),
        ),
    ]
