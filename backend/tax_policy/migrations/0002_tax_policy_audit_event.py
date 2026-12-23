from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion


def install_append_only_guard(apps, schema_editor):
    if schema_editor.connection.vendor != "postgresql":
        return
    schema_editor.execute("""
        CREATE OR REPLACE FUNCTION tax_policy_audit_immutable_guard()
        RETURNS trigger LANGUAGE plpgsql AS $function$
        DECLARE
            policy_business_id bigint;
        BEGIN
            IF TG_OP = 'INSERT' THEN
                SELECT business_id INTO policy_business_id
                  FROM tax_policy_version
                 WHERE id = NEW.policy_version_id;
                IF policy_business_id IS NULL
                   OR policy_business_id IS DISTINCT FROM NEW.business_id THEN
                    RAISE EXCEPTION 'Audit event and policy must belong to the same Business'
                        USING ERRCODE = '23514';
                END IF;
                RETURN NEW;
            END IF;
            RAISE EXCEPTION 'Tax Policy audit events are append-only'
                USING ERRCODE = '55000';
        END;
        $function$;
    """)
    schema_editor.execute("""
        CREATE TRIGGER tax_policy_audit_immutable
        BEFORE INSERT OR UPDATE OR DELETE ON tax_policy_audit_event
        FOR EACH ROW EXECUTE FUNCTION tax_policy_audit_immutable_guard();
    """)


def remove_append_only_guard(apps, schema_editor):
    if schema_editor.connection.vendor != "postgresql":
        return
    schema_editor.execute(
        "DROP TRIGGER IF EXISTS tax_policy_audit_immutable ON tax_policy_audit_event"
    )
    schema_editor.execute(
        "DROP FUNCTION IF EXISTS tax_policy_audit_immutable_guard()"
    )


class Migration(migrations.Migration):
    dependencies = [
        ("tax_policy", "0001_initial"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name="TaxPolicyAuditEvent",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("event_type", models.CharField(choices=[("draft_created", "Draft created"), ("draft_updated", "Draft updated"), ("draft_validated", "Draft validated"), ("published", "Published"), ("retired", "Retired")], max_length=24)),
                ("revision", models.PositiveIntegerField()),
                ("content_digest", models.CharField(blank=True, default="", max_length=64)),
                ("details", models.JSONField(default=dict)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("actor", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="tax_policy_audit_events", to=settings.AUTH_USER_MODEL)),
                ("business", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="tax_policy_audit_events", to="accounts.business")),
                ("policy_version", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="audit_events", to="tax_policy.taxpolicyversion")),
            ],
            options={
                "db_table": "tax_policy_audit_event",
                "ordering": ("created_at", "pk"),
            },
        ),
        migrations.AddIndex(
            model_name="taxpolicyauditevent",
            index=models.Index(fields=["business", "created_at"], name="tax_policy_audit_scope_ix"),
        ),
        migrations.AddIndex(
            model_name="taxpolicyauditevent",
            index=models.Index(fields=["policy_version", "created_at"], name="tax_policy_audit_policy_ix"),
        ),
        migrations.RunPython(install_append_only_guard, remove_append_only_guard),
    ]
