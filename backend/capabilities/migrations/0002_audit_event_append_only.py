"""Enforce append-only capability audit events in PostgreSQL.

Retention/archival is intentionally not automated here: no retention period or
archive destination has been approved. Any future retention mechanism must be a
separately reviewed privileged maintenance path.
"""
from django.db import migrations


CREATE_FUNCTION = """
CREATE OR REPLACE FUNCTION eathub_reject_capability_audit_mutation()
RETURNS trigger
LANGUAGE plpgsql
AS $$
BEGIN
    RAISE EXCEPTION 'Capability audit events are append-only'
        USING ERRCODE = '23514';
    RETURN NULL;
END;
$$;
"""

CREATE_ROW_TRIGGER = """
CREATE TRIGGER eathub_capability_audit_no_row_mutation
BEFORE UPDATE OR DELETE ON capability_audit_event
FOR EACH ROW
EXECUTE FUNCTION eathub_reject_capability_audit_mutation();
"""

CREATE_TRUNCATE_TRIGGER = """
CREATE TRIGGER eathub_capability_audit_no_truncate
BEFORE TRUNCATE ON capability_audit_event
FOR EACH STATEMENT
EXECUTE FUNCTION eathub_reject_capability_audit_mutation();
"""


def install_guards(apps, schema_editor):
    if schema_editor.connection.vendor != "postgresql":
        return
    schema_editor.execute(CREATE_FUNCTION)
    schema_editor.execute(CREATE_ROW_TRIGGER)
    schema_editor.execute(CREATE_TRUNCATE_TRIGGER)


def remove_guards(apps, schema_editor):
    if schema_editor.connection.vendor != "postgresql":
        return
    schema_editor.execute(
        "DROP TRIGGER IF EXISTS eathub_capability_audit_no_truncate "
        "ON capability_audit_event"
    )
    schema_editor.execute(
        "DROP TRIGGER IF EXISTS eathub_capability_audit_no_row_mutation "
        "ON capability_audit_event"
    )
    schema_editor.execute(
        "DROP FUNCTION IF EXISTS eathub_reject_capability_audit_mutation()"
    )


class Migration(migrations.Migration):
    dependencies = [
        ("capabilities", "0001_initial"),
    ]

    operations = [
        migrations.RunPython(install_guards, remove_guards),
    ]
