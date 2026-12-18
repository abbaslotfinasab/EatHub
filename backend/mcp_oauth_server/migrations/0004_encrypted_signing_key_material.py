from django.db import migrations, models
from django.utils import timezone


def invalidate_legacy_signing_keys(apps, schema_editor):
    """External secret references cannot be converted without importing secrets.

    Fail closed: preserve historical rows as revoked audit tombstones. Operators
    must stage fresh keys from private material after the runtime root key is set.
    """
    SigningKey = apps.get_model("mcp_oauth_server", "OAuthSigningKey")
    now = timezone.now()
    SigningKey.objects.all().update(
        status="revoked",
        retired_at=now,
        revoked_at=now,
        verify_until=None,
    )


class Migration(migrations.Migration):
    dependencies = [
        ("mcp_oauth_server", "0003_oauth_lifecycle_permissions"),
    ]

    operations = [
        migrations.AddField(
            model_name="oauthsigningkey",
            name="encrypted_private_key",
            field=models.TextField(default="", editable=False),
            preserve_default=False,
        ),
        migrations.AddField(
            model_name="oauthsigningkey",
            name="encryption_key_version",
            field=models.PositiveSmallIntegerField(default=1, editable=False),
        ),
        migrations.RunPython(invalidate_legacy_signing_keys, migrations.RunPython.noop),
        migrations.RemoveField(
            model_name="oauthsigningkey",
            name="secret_reference",
        ),
    ]
