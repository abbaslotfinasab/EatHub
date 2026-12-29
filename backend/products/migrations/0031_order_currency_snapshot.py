from django.db import migrations, models
from django.core.validators import RegexValidator


def install_currency_immutability_trigger(apps, schema_editor):
    if schema_editor.connection.vendor != "postgresql":
        return
    Order = apps.get_model("products", "Order")
    table = schema_editor.quote_name(Order._meta.db_table)
    with schema_editor.connection.cursor() as cursor:
        cursor.execute(f"""
            CREATE OR REPLACE FUNCTION prevent_order_currency_snapshot_change()
            RETURNS trigger AS $$
            BEGIN
                IF OLD.currency IS DISTINCT FROM NEW.currency THEN
                    RAISE EXCEPTION 'Order currency snapshot is immutable';
                END IF;
                RETURN NEW;
            END;
            $$ LANGUAGE plpgsql;
        """)
        cursor.execute(f"DROP TRIGGER IF EXISTS order_currency_snapshot_immutable ON {table}")
        cursor.execute(f"""
            CREATE TRIGGER order_currency_snapshot_immutable
            BEFORE UPDATE OF currency ON {table}
            FOR EACH ROW EXECUTE FUNCTION prevent_order_currency_snapshot_change()
        """)


def remove_currency_immutability_trigger(apps, schema_editor):
    if schema_editor.connection.vendor != "postgresql":
        return
    Order = apps.get_model("products", "Order")
    table = schema_editor.quote_name(Order._meta.db_table)
    with schema_editor.connection.cursor() as cursor:
        cursor.execute(f"DROP TRIGGER IF EXISTS order_currency_snapshot_immutable ON {table}")
        cursor.execute("DROP FUNCTION IF EXISTS prevent_order_currency_snapshot_change()")


class Migration(migrations.Migration):
    dependencies = [
        ("accounts", "0024_business_default_currency"),
        ("products", "0030_order_payment_event"),
    ]
    operations = [
        migrations.AddField(
            model_name="order",
            name="currency",
            field=models.CharField(
                max_length=3,
                null=True,
                blank=True,
                validators=[RegexValidator(r"^[A-Z]{3}$", "Use a three-letter uppercase currency code.")],
            ),
        ),
        migrations.RunPython(install_currency_immutability_trigger, remove_currency_immutability_trigger),
    ]
