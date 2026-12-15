from django.db import migrations


class Migration(migrations.Migration):
    dependencies = [
        ("mcp_oauth_server", "0002_oauth_signing_key"),
    ]

    operations = [
        migrations.AlterModelOptions(
            name="oauthclient",
            options={
                "ordering": ("display_name", "pk"),
                "permissions": [
                    ("manage_oauth_clients", "Can manage EatHub OAuth clients"),
                ],
            },
        ),
        migrations.AlterModelOptions(
            name="oauthsigningkey",
            options={
                "ordering": ("-created_at", "-pk"),
                "permissions": [
                    ("manage_oauth_signing_keys", "Can manage EatHub OAuth signing keys"),
                ],
            },
        ),
    ]
