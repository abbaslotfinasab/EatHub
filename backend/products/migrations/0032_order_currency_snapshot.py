from django.db import migrations, models


def install_order_currency_snapshot_guard(apps, schema_editor):
    if schema_editor.connection.vendor != "postgresql":
        return
    schema_editor.execute("""
        CREATE OR REPLACE FUNCTION prevent_order_currency_snapshot_mutation()
        RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF NEW.currency_code IS DISTINCT FROM OLD.currency_code THEN
                RAISE EXCEPTION 'Order currency snapshots are immutable'
                    USING ERRCODE = '55000';
            END IF;
            RETURN NEW;
        END;
        $$;
    """)
    schema_editor.execute("""
        CREATE TRIGGER order_currency_snapshot_no_update
        BEFORE UPDATE OF currency_code ON products_order
        FOR EACH ROW EXECUTE FUNCTION prevent_order_currency_snapshot_mutation();
    """)


def remove_order_currency_snapshot_guard(apps, schema_editor):
    if schema_editor.connection.vendor != "postgresql":
        return
    schema_editor.execute(
        "DROP TRIGGER IF EXISTS order_currency_snapshot_no_update ON products_order;"
    )
    schema_editor.execute(
        "DROP FUNCTION IF EXISTS prevent_order_currency_snapshot_mutation();"
    )


class Migration(migrations.Migration):
    dependencies = [
        ("products", "0031_cart_draft"),
        ("accounts", "0023_business_currency_code"),
    ]

    operations = [
        migrations.AddField(
            model_name="order",
            name="currency_code",
            field=models.CharField(blank=True, editable=False, max_length=3, null=True),
        ),
        migrations.RunPython(
            install_order_currency_snapshot_guard,
            reverse_code=remove_order_currency_snapshot_guard,
        ),
    ]
