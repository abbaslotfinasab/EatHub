from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion


def install_order_refund_guards(apps, schema_editor):
    if schema_editor.connection.vendor != "postgresql":
        return
    schema_editor.execute("""
        CREATE OR REPLACE FUNCTION prevent_order_refund_mutation()
        RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            RAISE EXCEPTION 'Completed order refunds are immutable'
                USING ERRCODE = '55000';
        END;
        $$;
    """)
    schema_editor.execute("""
        CREATE TRIGGER order_refund_no_update_delete
        BEFORE UPDATE OR DELETE ON products_orderrefund
        FOR EACH ROW EXECUTE FUNCTION prevent_order_refund_mutation();
    """)


def remove_order_refund_guards(apps, schema_editor):
    if schema_editor.connection.vendor != "postgresql":
        return
    schema_editor.execute(
        "DROP TRIGGER IF EXISTS order_refund_no_update_delete ON products_orderrefund;"
    )
    schema_editor.execute(
        "DROP FUNCTION IF EXISTS prevent_order_refund_mutation();"
    )


class Migration(migrations.Migration):
    dependencies = [
        ("financial", "0001_model_ownership"),
        ("products", "0030_order_payment_event"),
    ]

    operations = [
        migrations.AddField(
            model_name="orderrefund",
            name="currency",
            field=models.CharField(blank=True, max_length=3, null=True),
        ),
        migrations.AddField(
            model_name="orderrefund",
            name="amount_minor",
            field=models.PositiveBigIntegerField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="orderrefund",
            name="original_payment_event",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="refunds",
                to="products.orderpaymentevent",
            ),
        ),
        migrations.AddField(
            model_name="orderrefund",
            name="external_refund_confirmed",
            field=models.BooleanField(default=False),
        ),
        migrations.AlterField(
            model_name="orderrefund",
            name="actor",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="order_refunds",
                to=settings.AUTH_USER_MODEL,
            ),
        ),
        migrations.AddConstraint(
            model_name="orderrefund",
            constraint=models.CheckConstraint(
                condition=(
                    models.Q(("currency__isnull", True), ("amount_minor__isnull", True))
                    | models.Q(("currency__isnull", False), ("amount_minor__gt", 0))
                ),
                name="order_refund_currency_amount_ck",
            ),
        ),
        migrations.AddConstraint(
            model_name="orderrefund",
            constraint=models.CheckConstraint(
                condition=(
                    models.Q(("external_refund_confirmed", False))
                    | models.Q(("original_payment_event__isnull", False))
                ),
                name="order_refund_external_evidence_ck",
            ),
        ),
        migrations.AddConstraint(
            model_name="orderrefund",
            constraint=models.UniqueConstraint(
                condition=models.Q(("original_payment_event__isnull", False)),
                fields=("original_payment_event",),
                name="order_refund_original_payment_uq",
            ),
        ),
        migrations.RunPython(
            install_order_refund_guards,
            reverse_code=remove_order_refund_guards,
        ),
    ]
