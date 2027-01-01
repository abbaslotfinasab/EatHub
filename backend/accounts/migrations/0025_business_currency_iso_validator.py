from django.db import migrations, models

import accounts.currency


class Migration(migrations.Migration):
    dependencies = [("accounts", "0024_business_default_currency")]
    operations = [
        migrations.AlterField(
            model_name="business",
            name="default_currency",
            field=models.CharField(
                blank=True,
                max_length=3,
                null=True,
                validators=[accounts.currency.validate_iso_4217_currency],
            ),
        ),
    ]
