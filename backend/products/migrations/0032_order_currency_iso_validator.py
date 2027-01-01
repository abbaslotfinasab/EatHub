from django.db import migrations, models

import accounts.currency


class Migration(migrations.Migration):
    dependencies = [
        ("accounts", "0025_business_currency_iso_validator"),
        ("products", "0031_order_currency_snapshot"),
    ]
    operations = [
        migrations.AlterField(
            model_name="order",
            name="currency",
            field=models.CharField(
                blank=True,
                max_length=3,
                null=True,
                validators=[accounts.currency.validate_iso_4217_currency],
            ),
        ),
    ]
