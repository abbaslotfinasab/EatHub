import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models
from django.core.validators import MaxValueValidator, MinValueValidator


def install_tax_policy_guards(apps, schema_editor):
    if schema_editor.connection.vendor != "postgresql":
        return

    schema_editor.execute("""
        CREATE OR REPLACE FUNCTION tax_policy_profile_revision_guard()
        RETURNS trigger LANGUAGE plpgsql AS $func$
        BEGIN
            IF NEW.business_id IS DISTINCT FROM OLD.business_id THEN
                RAISE EXCEPTION 'A tax profile cannot move between Businesses'
                    USING ERRCODE = '55000';
            END IF;
            IF NEW.jurisdiction_code IS DISTINCT FROM OLD.jurisdiction_code THEN
                IF NEW.revision <> OLD.revision + 1 THEN
                    RAISE EXCEPTION 'A jurisdiction change requires the next tax profile revision'
                        USING ERRCODE = '23514';
                END IF;
            ELSIF NEW.revision <> OLD.revision THEN
                RAISE EXCEPTION 'Tax profile revision can only advance with a jurisdiction change'
                    USING ERRCODE = '23514';
            END IF;
            RETURN NEW;
        END;
        $func$;
    """)
    schema_editor.execute("""
        CREATE TRIGGER tax_policy_profile_revision_guard
        BEFORE UPDATE ON tax_policy_profile
        FOR EACH ROW EXECUTE FUNCTION tax_policy_profile_revision_guard();
    """)

    schema_editor.execute("""
        CREATE OR REPLACE FUNCTION tax_policy_category_identity_guard()
        RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF NEW.business_id IS DISTINCT FROM OLD.business_id
               OR NEW.code IS DISTINCT FROM OLD.code THEN
                RAISE EXCEPTION 'Tax category ownership and code are immutable'
                    USING ERRCODE = '55000';
            END IF;
            RETURN NEW;
        END;
        $$;
    """)
    schema_editor.execute("""
        CREATE TRIGGER tax_policy_category_identity_no_update
        BEFORE UPDATE OF business_id, code ON tax_policy_category
        FOR EACH ROW EXECUTE FUNCTION tax_policy_category_identity_guard();
    """)

    schema_editor.execute("""
        CREATE OR REPLACE FUNCTION tax_policy_category_delete_guard()
        RETURNS trigger LANGUAGE plpgsql AS $func$
        BEGIN
            RAISE EXCEPTION 'Tax categories are retained; retire them instead of deleting'
                USING ERRCODE = '55000';
        END;
        $func$;
    """)
    schema_editor.execute("""
        CREATE TRIGGER tax_policy_category_no_delete
        BEFORE DELETE ON tax_policy_category
        FOR EACH ROW EXECUTE FUNCTION tax_policy_category_delete_guard();
    """)

    schema_editor.execute("""
        CREATE OR REPLACE FUNCTION tax_policy_version_content_guard()
        RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF NEW.business_id IS DISTINCT FROM OLD.business_id
               OR NEW.version IS DISTINCT FROM OLD.version THEN
                RAISE EXCEPTION 'Tax policy Business ownership and version number are immutable'
                    USING ERRCODE = '55000';
            END IF;

            IF OLD.status IN ('published', 'retired') THEN
                IF NEW.jurisdiction_code IS DISTINCT FROM OLD.jurisdiction_code
                   OR NEW.effective_from IS DISTINCT FROM OLD.effective_from
                   OR NEW.revision IS DISTINCT FROM OLD.revision
                   OR NEW.content_digest IS DISTINCT FROM OLD.content_digest
                   OR NEW.change_reason IS DISTINCT FROM OLD.change_reason
                   OR NEW.created_by_id IS DISTINCT FROM OLD.created_by_id
                   OR NEW.published_by_id IS DISTINCT FROM OLD.published_by_id
                   OR NEW.published_at IS DISTINCT FROM OLD.published_at
                   OR NEW.status = 'draft' THEN
                    RAISE EXCEPTION 'Published tax policy content is immutable'
                        USING ERRCODE = '55000';
                END IF;
            END IF;

            IF OLD.status = 'retired'
               AND (NEW.status IS DISTINCT FROM OLD.status
                    OR NEW.effective_to IS DISTINCT FROM OLD.effective_to
                    OR NEW.retired_at IS DISTINCT FROM OLD.retired_at) THEN
                RAISE EXCEPTION 'Retired tax policy versions are immutable'
                    USING ERRCODE = '55000';
            END IF;
            RETURN NEW;
        END;
        $$;
    """)
    schema_editor.execute("""
        CREATE TRIGGER tax_policy_version_content_no_update
        BEFORE UPDATE ON tax_policy_version
        FOR EACH ROW EXECUTE FUNCTION tax_policy_version_content_guard();
    """)
    schema_editor.execute("""
        CREATE OR REPLACE FUNCTION tax_policy_version_no_delete_guard()
        RETURNS trigger LANGUAGE plpgsql AS $func$
        BEGIN
            RAISE EXCEPTION 'Tax policy versions are retained for audit'
                USING ERRCODE = '55000';
        END;
        $func$;
    """)
    schema_editor.execute("""
        CREATE TRIGGER tax_policy_version_no_delete
        BEFORE DELETE ON tax_policy_version
        FOR EACH ROW EXECUTE FUNCTION tax_policy_version_no_delete_guard();
    """)

    schema_editor.execute("""
        CREATE OR REPLACE FUNCTION tax_policy_treatment_write_guard()
        RETURNS trigger LANGUAGE plpgsql AS $$
        DECLARE
            target_policy_id bigint;
            target_category_id bigint;
            policy_business_id bigint;
            category_business_id bigint;
            policy_status varchar(16);
            old_policy_status varchar(16);
        BEGIN
            IF TG_OP = 'DELETE' THEN
                target_policy_id := OLD.policy_version_id;
            ELSE
                target_policy_id := NEW.policy_version_id;
                target_category_id := NEW.tax_category_id;
            END IF;

            SELECT business_id, status
              INTO policy_business_id, policy_status
              FROM tax_policy_version
             WHERE id = target_policy_id
             FOR KEY SHARE;

            IF policy_status IS DISTINCT FROM 'draft' THEN
                RAISE EXCEPTION 'Tax treatments can only change while policy is draft'
                    USING ERRCODE = '55000';
            END IF;

            IF TG_OP = 'UPDATE' AND OLD.policy_version_id IS DISTINCT FROM NEW.policy_version_id THEN
                SELECT status INTO old_policy_status
                  FROM tax_policy_version
                 WHERE id = OLD.policy_version_id
                 FOR KEY SHARE;
                IF old_policy_status IS DISTINCT FROM 'draft' THEN
                    RAISE EXCEPTION 'Published tax treatments cannot be moved'
                        USING ERRCODE = '55000';
                END IF;
            END IF;

            IF TG_OP <> 'DELETE' THEN
                SELECT business_id
                  INTO category_business_id
                  FROM tax_policy_category
                 WHERE id = target_category_id
                 FOR KEY SHARE;

                IF category_business_id IS DISTINCT FROM policy_business_id THEN
                    RAISE EXCEPTION 'Tax category and policy version must share a Business'
                        USING ERRCODE = '23514';
                END IF;
                RETURN NEW;
            END IF;
            RETURN OLD;
        END;
        $$;
    """)
    schema_editor.execute("""
        CREATE TRIGGER tax_policy_treatment_write_guard
        BEFORE INSERT OR UPDATE OR DELETE ON tax_policy_treatment
        FOR EACH ROW EXECUTE FUNCTION tax_policy_treatment_write_guard();
    """)


def remove_tax_policy_guards(apps, schema_editor):
    if schema_editor.connection.vendor != "postgresql":
        return
    for table, trigger, function in (
        ("tax_policy_profile", "tax_policy_profile_revision_guard", "tax_policy_profile_revision_guard"),
        ("tax_policy_category", "tax_policy_category_identity_no_update", "tax_policy_category_identity_guard"),
        ("tax_policy_category", "tax_policy_category_no_delete", "tax_policy_category_delete_guard"),
        ("tax_policy_version", "tax_policy_version_content_no_update", "tax_policy_version_content_guard"),
        ("tax_policy_version", "tax_policy_version_no_delete", "tax_policy_version_no_delete_guard"),
        ("tax_policy_treatment", "tax_policy_treatment_write_guard", "tax_policy_treatment_write_guard"),
    ):
        schema_editor.execute(f"DROP TRIGGER IF EXISTS {trigger} ON {table};")
        schema_editor.execute(f"DROP FUNCTION IF EXISTS {function}();")


class Migration(migrations.Migration):
    initial = True

    dependencies = [
        ("accounts", "0024_tax_policy_rbac_permissions"),
        ("products", "0032_order_currency_snapshot"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name="TaxProfile",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("jurisdiction_code", models.CharField(max_length=32)),
                ("revision", models.PositiveIntegerField(default=1)),
                ("business", models.OneToOneField(on_delete=django.db.models.deletion.PROTECT, related_name="tax_profile", to="accounts.business")),
                ("configured_by", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name="configured_tax_profiles", to=settings.AUTH_USER_MODEL)),
            ],
            options={"db_table": "tax_policy_profile"},
        ),
        migrations.CreateModel(
            name="TaxCategory",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("code", models.CharField(max_length=32)),
                ("display_name", models.CharField(max_length=120)),
                ("is_active", models.BooleanField(default=True)),
                ("business", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="tax_categories", to="accounts.business")),
            ],
            options={"db_table": "tax_policy_category", "ordering": ("code", "pk")},
        ),
        migrations.CreateModel(
            name="TaxPolicyVersion",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("version", models.PositiveIntegerField()),
                ("jurisdiction_code", models.CharField(max_length=32)),
                ("status", models.CharField(choices=[("draft", "Draft"), ("published", "Published"), ("retired", "Retired")], default="draft", max_length=16)),
                ("effective_from", models.DateTimeField()),
                ("effective_to", models.DateTimeField(blank=True, null=True)),
                ("revision", models.PositiveIntegerField(default=1)),
                ("content_digest", models.CharField(blank=True, default="", max_length=64)),
                ("change_reason", models.CharField(max_length=500)),
                ("business", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="tax_policy_versions", to="accounts.business")),
                ("created_by", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="created_tax_policy_versions", to=settings.AUTH_USER_MODEL)),
                ("published_by", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name="published_tax_policy_versions", to=settings.AUTH_USER_MODEL)),
            ],
            options={"db_table": "tax_policy_version", "ordering": ("-version",)},
        ),
        migrations.AddField(
            model_name="taxpolicyversion",
            name="published_at",
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="taxpolicyversion",
            name="retired_at",
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.CreateModel(
            name="TaxTreatment",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("order_type", models.CharField(choices=[("dine_in", "Dine In"), ("takeaway", "Takeaway"), ("delivery", "Delivery")], max_length=20)),
                ("treatment_kind", models.CharField(choices=[("taxable", "Taxable"), ("exempt", "Explicitly Exempt")], max_length=12)),
                ("rate", models.DecimalField(blank=True, decimal_places=6, max_digits=9, null=True)),
                ("rounding_mode", models.CharField(choices=[("ROUND_HALF_UP", "Half up"), ("ROUND_HALF_EVEN", "Half even"), ("ROUND_HALF_DOWN", "Half down"), ("ROUND_UP", "Away from zero"), ("ROUND_DOWN", "Toward zero"), ("ROUND_CEILING", "Toward positive infinity"), ("ROUND_FLOOR", "Toward negative infinity"), ("ROUND_05UP", "05 up")], max_length=20)),
                ("rounding_precision", models.PositiveSmallIntegerField(validators=[MinValueValidator(0), MaxValueValidator(6)])),
                ("policy_version", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="treatments", to="tax_policy.taxpolicyversion")),
                ("tax_category", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="policy_treatments", to="tax_policy.taxcategory")),
            ],
            options={"db_table": "tax_policy_treatment"},
        ),
        migrations.AddConstraint(
            model_name="taxprofile",
            constraint=models.CheckConstraint(condition=models.Q(revision__gte=1), name="tax_profile_revision_ck"),
        ),
        migrations.AddConstraint(
            model_name="taxprofile",
            constraint=models.CheckConstraint(condition=models.Q(jurisdiction_code__regex=r"^[A-Z]{2}(-[A-Z0-9]{1,8}){0,3}$"), name="tax_profile_jurisdiction_norm_ck"),
        ),
        migrations.AddConstraint(
            model_name="taxcategory",
            constraint=models.UniqueConstraint(fields=("business", "code"), name="tax_category_business_code_uq"),
        ),
        migrations.AddConstraint(
            model_name="taxcategory",
            constraint=models.CheckConstraint(condition=~models.Q(code=""), name="tax_category_code_nonempty_ck"),
        ),
        migrations.AddConstraint(
            model_name="taxcategory",
            constraint=models.CheckConstraint(condition=models.Q(code__regex=r"^[A-Z][A-Z0-9_]{0,31}$"), name="tax_category_code_format_ck"),
        ),
        migrations.AddIndex(
            model_name="taxcategory",
            index=models.Index(fields=["business", "is_active", "code"], name="tax_category_scope_active_ix"),
        ),
        migrations.AddConstraint(
            model_name="taxpolicyversion",
            constraint=models.UniqueConstraint(fields=("business", "version"), name="tax_policy_business_version_uq"),
        ),
        migrations.AddConstraint(
            model_name="taxpolicyversion",
            constraint=models.CheckConstraint(condition=models.Q(version__gte=1) & models.Q(revision__gte=1), name="tax_policy_version_revision_ck"),
        ),
        migrations.AddConstraint(
            model_name="taxpolicyversion",
            constraint=models.CheckConstraint(condition=models.Q(jurisdiction_code=Upper("jurisdiction_code")) & ~models.Q(jurisdiction_code=""), name="tax_policy_jurisdiction_norm_ck"),
        ),
        migrations.AddConstraint(
            model_name="taxpolicyversion",
            constraint=models.CheckConstraint(condition=models.Q(effective_to__isnull=True) | models.Q(effective_to__gt=models.F("effective_from")), name="tax_policy_effective_interval_ck"),
        ),
        migrations.AddConstraint(
            model_name="taxpolicyversion",
            constraint=models.CheckConstraint(condition=(models.Q(status="draft", published_by__isnull=True, published_at__isnull=True, retired_at__isnull=True) | models.Q(status="published", published_by__isnull=False, published_at__isnull=False, retired_at__isnull=True) | models.Q(status="retired", published_by__isnull=False, published_at__isnull=False, retired_at__isnull=False, effective_to__isnull=False)), name="tax_policy_lifecycle_metadata_ck"),
        ),
        migrations.AddIndex(
            model_name="taxpolicyversion",
            index=models.Index(fields=["business", "status", "effective_from"], name="tax_policy_scope_status_ix"),
        ),
        migrations.AddConstraint(
            model_name="taxtreatment",
            constraint=models.UniqueConstraint(fields=("policy_version", "tax_category", "order_type"), name="tax_treatment_resolution_key_uq"),
        ),
        migrations.AddConstraint(
            model_name="taxtreatment",
            constraint=models.CheckConstraint(condition=(models.Q(treatment_kind="taxable", rate__isnull=False, rate__gte=0) | models.Q(treatment_kind="exempt", rate__isnull=True)), name="tax_treatment_kind_rate_ck"),
        ),
        migrations.AddConstraint(
            model_name="taxtreatment",
            constraint=models.CheckConstraint(condition=models.Q(rounding_precision__gte=0) & models.Q(rounding_precision__lte=6), name="tax_treatment_rounding_precision_ck"),
        ),
        migrations.AddConstraint(
            model_name="taxtreatment",
            constraint=models.CheckConstraint(condition=models.Q(order_type__in=("dine_in", "takeaway", "delivery")), name="tax_treatment_order_type_ck"),
        ),
        migrations.AddConstraint(
            model_name="taxtreatment",
            constraint=models.CheckConstraint(condition=models.Q(treatment_kind__in=("taxable", "exempt")), name="tax_treatment_kind_ck"),
        ),
        migrations.AddConstraint(
            model_name="taxtreatment",
            constraint=models.CheckConstraint(condition=models.Q(rounding_mode__in=("ROUND_HALF_UP", "ROUND_HALF_EVEN", "ROUND_HALF_DOWN", "ROUND_UP", "ROUND_DOWN", "ROUND_CEILING", "ROUND_FLOOR", "ROUND_05UP")), name="tax_treatment_rounding_mode_ck"),
        ),
        migrations.AddIndex(
            model_name="taxtreatment",
            index=models.Index(fields=["policy_version", "order_type"], name="tax_treatment_policy_order_ix"),
        ),
        migrations.RunPython(install_tax_policy_guards, reverse_code=remove_tax_policy_guards),
    ]
