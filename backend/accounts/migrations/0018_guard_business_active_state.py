from django.db import migrations


CREATE_GUARD = r"""
CREATE OR REPLACE FUNCTION eathub_guard_business_active_state()
RETURNS trigger
LANGUAGE plpgsql
AS $$
BEGIN
    IF OLD.is_active IS DISTINCT FROM NEW.is_active THEN
        IF OLD.is_active IS FALSE AND NEW.is_active IS TRUE THEN
            RAISE EXCEPTION 'Business activation is irreversible'
                USING ERRCODE = '23514';
        END IF;

        IF current_setting('eathub.business_lifecycle_write', true) IS DISTINCT FROM 'on' THEN
            RAISE EXCEPTION 'Business.is_active must be changed through the lifecycle service'
                USING ERRCODE = '23514';
        END IF;
    END IF;

    RETURN NEW;
END;
$$;

CREATE TRIGGER eathub_business_active_state_guard
BEFORE UPDATE OF is_active ON accounts_business
FOR EACH ROW
EXECUTE FUNCTION eathub_guard_business_active_state();
"""

DROP_GUARD = """
DROP TRIGGER IF EXISTS eathub_business_active_state_guard ON accounts_business;
DROP FUNCTION IF EXISTS eathub_guard_business_active_state();
"""


def install_guard(apps, schema_editor):
    if schema_editor.connection.vendor == "postgresql":
        schema_editor.execute(CREATE_GUARD)


def remove_guard(apps, schema_editor):
    if schema_editor.connection.vendor == "postgresql":
        schema_editor.execute(DROP_GUARD)


class Migration(migrations.Migration):
    dependencies = [
        ("accounts", "0017_default_order_view_permission"),
    ]

    operations = [
        migrations.RunPython(install_guard, remove_guard),
    ]
