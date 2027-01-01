from django.db import migrations, models
from django.core.validators import RegexValidator


class Migration(migrations.Migration):
    dependencies = [("accounts", "0023_owner_employee_deactivation_permission")]
    operations = [
        migrations.AddField(
            model_name="business",
            name="default_currency",
            field=models.CharField(
                max_length=3,
                null=True,
                blank=True,
                validators=[RegexValidator(r"^[A-Z]{3}$", "Use a three-letter uppercase currency code.")],
            ),
        ),
    ]
