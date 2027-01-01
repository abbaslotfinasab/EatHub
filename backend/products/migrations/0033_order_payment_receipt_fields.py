from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("products", "0032_order_currency_iso_validator"),
    ]

    operations = [
        migrations.AddField(
            model_name="orderpaymentevent",
            name="amount_minor",
            field=models.PositiveBigIntegerField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="orderpaymentevent",
            name="currency",
            field=models.CharField(blank=True, max_length=3, null=True),
        ),
        migrations.AddField(
            model_name="orderpaymentevent",
            name="source",
            field=models.CharField(blank=True, max_length=16, null=True),
        ),
        migrations.AddField(
            model_name="orderpaymentevent",
            name="reference",
            field=models.CharField(blank=True, default="", max_length=128),
        ),
        migrations.AddField(
            model_name="orderpaymentevent",
            name="idempotency_key",
            field=models.UUIDField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="orderpaymentevent",
            name="payload_fingerprint",
            field=models.CharField(blank=True, max_length=64, null=True),
        ),
        migrations.AddConstraint(
            model_name="orderpaymentevent",
            constraint=models.UniqueConstraint(
                condition=models.Q(idempotency_key__isnull=False),
                fields=("business", "idempotency_key"),
                name="order_payment_evt_idem_uq",
            ),
        ),
    ]
