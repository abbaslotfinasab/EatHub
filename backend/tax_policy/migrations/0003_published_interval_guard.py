from django.db import migrations


def install_published_interval_guard(apps, schema_editor):
    if schema_editor.connection.vendor != "postgresql":
        return

    schema_editor.execute("""
        CREATE OR REPLACE FUNCTION tax_policy_published_interval_guard()
        RETURNS trigger LANGUAGE plpgsql AS $function$
        DECLARE
            overlapping_policy_id bigint;
            lock_key bigint;
        BEGIN
            IF NEW.status <> 'published' THEN
                RETURN NEW;
            END IF;

            -- Serialize interval checks per Business and jurisdiction. Advisory
            -- transaction locks avoid requiring btree_gist or extension privileges.
            lock_key := hashtextextended(
                NEW.business_id::text || ':' || NEW.jurisdiction_code, 0
            );
            PERFORM pg_advisory_xact_lock(lock_key);

            SELECT id
              INTO overlapping_policy_id
              FROM tax_policy_version existing
             WHERE existing.business_id = NEW.business_id
               AND existing.jurisdiction_code = NEW.jurisdiction_code
               AND existing.status = 'published'
               AND existing.id IS DISTINCT FROM NEW.id
               AND (existing.effective_to IS NULL
                    OR existing.effective_to > NEW.effective_from)
               AND (NEW.effective_to IS NULL
                    OR NEW.effective_to > existing.effective_from)
             ORDER BY existing.id
             LIMIT 1;

            IF overlapping_policy_id IS NOT NULL THEN
                RAISE EXCEPTION
                    'Published tax policy interval overlaps policy version %% ',
                    overlapping_policy_id
                    USING ERRCODE = '23P01';
            END IF;
            RETURN NEW;
        END;
        $function$;
    """)

    schema_editor.execute("""
        CREATE TRIGGER tax_policy_published_interval_guard
        BEFORE INSERT OR UPDATE OF status, business_id, jurisdiction_code,
                                   effective_from, effective_to
        ON tax_policy_version
        FOR EACH ROW
        EXECUTE FUNCTION tax_policy_published_interval_guard();
    """)


def remove_published_interval_guard(apps, schema_editor):
    if schema_editor.connection.vendor != "postgresql":
        return
    schema_editor.execute(
        "DROP TRIGGER IF EXISTS tax_policy_published_interval_guard ON tax_policy_version"
    )
    schema_editor.execute(
        "DROP FUNCTION IF EXISTS tax_policy_published_interval_guard()"
    )


class Migration(migrations.Migration):
    dependencies = [
        ("tax_policy", "0002_tax_policy_audit_event"),
    ]

    operations = [
        migrations.RunPython(
            install_published_interval_guard,
            reverse_code=remove_published_interval_guard,
        ),
    ]
