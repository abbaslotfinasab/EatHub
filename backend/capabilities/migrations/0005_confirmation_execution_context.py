from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("capabilities", "0004_confirmation_execution_payload")]
    operations = [
        migrations.AddField(
            model_name="confirmationchallenge",
            name="execution_context",
            field=models.JSONField(blank=True, null=True),
        ),
    ]
