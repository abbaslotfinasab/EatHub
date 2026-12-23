from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("tax_policy", "0005_lock_published_interval_retirement"),
    ]

    operations = [
        migrations.AlterField(
            model_name="taxpolicyauditevent",
            name="event_type",
            field=models.CharField(
                choices=[
                    ("draft_created", "Draft created"),
                    ("draft_updated", "Draft updated"),
                    ("draft_validated", "Draft validated"),
                    ("published", "Published"),
                    ("superseded", "Superseded"),
                    ("retired", "Retired"),
                ],
                max_length=24,
            ),
        ),
    ]
