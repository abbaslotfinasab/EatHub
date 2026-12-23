from django.db import migrations


class Migration(migrations.Migration):
    dependencies = [
        ("tax_policy", "0006_alter_taxpolicyauditevent_event_type"),
    ]

    operations = [
        migrations.RemoveField(
            model_name="taxpolicyconfirmationchallenge",
            name="challenge_digest",
        ),
    ]
