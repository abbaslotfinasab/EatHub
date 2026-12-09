"""Reject row-level mutation of capability audit events in PostgreSQL.

TRUNCATE is controlled by database privileges rather than a trigger because
Django test database flushes use TRUNCATE. Production app roles must not receive
TRUNCATE, REFERENCES, TRIGGER, or ownership privileges on this table.
Retention/archival remains a separately reviewed privileged maintenance path.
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

def install_guards(apps, schema_editor):
    if schema_editor.connection.vendor != "postgresql":
        return
    schema_editor.execute(CREATE_FUNCTION)
    schema_editor.execute(CREATE_ROW_TRIGGER)


def remove_guards(apps, schema_editor):
    if schema_editor.connection.vendor != "postgresql":
        return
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
