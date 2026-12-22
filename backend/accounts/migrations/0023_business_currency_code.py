from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("accounts", "0022_owner_employee_role_management_permission"),
    ]

    operations = [
        migrations.AddField(
            model_name="business",
            name="currency_code",
            field=models.CharField(blank=True, default="", max_length=3),
        ),
    ]
