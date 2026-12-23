from django.db import migrations


def install_published_interval_lifecycle_lock(apps, schema_editor):
    if schema_editor.connection.vendor != "postgresql":
        return

    schema_editor.execute("""
        CREATE OR REPLACE FUNCTION tax_policy_published_interval_guard()
        RETURNS trigger LANGUAGE plpgsql AS $function$
        DECLARE
            overlapping_policy_id bigint;
            old_lock_key bigint;
            new_lock_key bigint;
        BEGIN
            -- Resolver reads use a shared advisory lock. Every transition that
            -- removes or adds a published interval must take the exclusive lock.
            IF TG_OP = 'UPDATE' AND OLD.status = 'published' THEN
                old_lock_key := hashtextextended(
                    OLD.business_id::text || ':' || OLD.jurisdiction_code, 0
                );
                PERFORM pg_advisory_xact_lock(old_lock_key);
            END IF;

            IF NEW.status = 'published' THEN
                new_lock_key := hashtextextended(
                    NEW.business_id::text || ':' || NEW.jurisdiction_code, 0
                );
                IF TG_OP <> 'UPDATE' OR OLD.status <> 'published'
                   OR old_lock_key IS DISTINCT FROM new_lock_key THEN
                    PERFORM pg_advisory_xact_lock(new_lock_key);
                END IF;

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
                        'Published tax policy interval overlaps policy version %%',
                        overlapping_policy_id
                        USING ERRCODE = '23P01';
                END IF;
            END IF;
            RETURN NEW;
        END;
        $function$;
    """)


def noop_reverse(apps, schema_editor):
    # The preceding migration owns the trigger lifecycle. This forward-only
    # replacement keeps resolver/writer serialization intact on rollback.
    return None


class Migration(migrations.Migration):
    dependencies = [
        ("tax_policy", "0004_tax_policy_confirmation_challenge"),
    ]

    operations = [
        migrations.RunPython(
            install_published_interval_lifecycle_lock,
            reverse_code=noop_reverse,
        ),
    ]
