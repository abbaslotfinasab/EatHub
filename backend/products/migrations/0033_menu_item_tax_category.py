from django.db import migrations, models
import django.db.models.deletion


def install_menu_item_tax_category_guard(apps, schema_editor):
    if schema_editor.connection.vendor != "postgresql":
        return
    schema_editor.execute("""
        CREATE OR REPLACE FUNCTION menu_item_tax_category_business_guard()
        RETURNS trigger LANGUAGE plpgsql AS $$
        DECLARE
            category_business_id bigint;
            category_active boolean;
        BEGIN
            IF NEW.tax_category_id IS NULL THEN
                RETURN NEW;
            END IF;

            SELECT business_id, is_active
              INTO category_business_id, category_active
              FROM tax_policy_category
             WHERE id = NEW.tax_category_id
             FOR KEY SHARE;

            IF category_business_id IS DISTINCT FROM NEW.business_id THEN
                RAISE EXCEPTION 'Menu item and tax category must belong to the same Business'
                    USING ERRCODE = '23514';
            END IF;
            IF category_active IS DISTINCT FROM TRUE THEN
                RAISE EXCEPTION 'Inactive tax categories cannot be assigned to menu items'
                    USING ERRCODE = '23514';
            END IF;
            RETURN NEW;
        END;
        $$;
    """)
    schema_editor.execute("""
        CREATE TRIGGER menu_item_tax_category_business_guard
        BEFORE INSERT OR UPDATE OF business_id, tax_category_id ON products_menuitem
        FOR EACH ROW EXECUTE FUNCTION menu_item_tax_category_business_guard();
    """)


def remove_menu_item_tax_category_guard(apps, schema_editor):
    if schema_editor.connection.vendor != "postgresql":
        return
    schema_editor.execute(
        "DROP TRIGGER IF EXISTS menu_item_tax_category_business_guard ON products_menuitem;"
    )
    schema_editor.execute(
        "DROP FUNCTION IF EXISTS menu_item_tax_category_business_guard();"
    )


class Migration(migrations.Migration):
    dependencies = [
        ("products", "0032_order_currency_snapshot"),
        ("tax_policy", "0001_initial"),
    ]

    operations = [
        migrations.AddField(
            model_name="menuitem",
            name="tax_category",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="menu_items",
                to="tax_policy.taxcategory",
            ),
        ),
        migrations.RunPython(
            install_menu_item_tax_category_guard,
            reverse_code=remove_menu_item_tax_category_guard,
        ),
    ]
