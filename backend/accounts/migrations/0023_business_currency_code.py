from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("accounts", "0022_owner_employee_role_management_permission"),
    ]

    operations = [
        ),
        migrations.AddField(
            model_name="business",
            name="currency_code",
            field=models.CharField(blank=True, default="", max_length=3),
        ),

        migrations.AddConstraint(
            model_name="business",
            constraint=models.CheckConstraint(
                condition=models.Q(currency_code__in=["", "AED", "AUD", "BHD", "BRL", "CAD", "CHF", "CNY", "CZK", "DKK", "EGP", "EUR", "GBP", "HKD", "HUF", "IDR", "INR", "IQD", "IRR", "JOD", "JPY", "KRW", "KWD", "MYR", "MXN", "NOK", "NZD", "OMR", "PHP", "PKR", "PLN", "QAR", "SAR", "SEK", "SGD", "THB", "TRY", "TWD", "USD", "VND", "ZAR"]),
                name="business_currency_code_supported",
            ),
    ]
