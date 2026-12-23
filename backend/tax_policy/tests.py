from datetime import datetime, timezone
from decimal import Decimal
from unittest import skipUnless

from django.core.exceptions import ValidationError
from django.db import DatabaseError, IntegrityError, connection, transaction
from django.test import TestCase

from accounts.models import Business, User
from products.models import Menu, MenuItem
from tax_policy.models import TaxCategory, TaxPolicyVersion, TaxProfile, TaxTreatment


class TaxPolicyPersistenceTests(TestCase):
    def setUp(self):
        self.owner = User.objects.create_user(
            email="tax-owner@example.test",
            password="not-a-real-password",
            name="Tax Owner",
        )
        self.business = Business.objects.create(name="Tax Business")
        self.other_business = Business.objects.create(name="Other Tax Business")
        self.category = TaxCategory.objects.create(
            business=self.business,
            code="STANDARD",
            display_name="Standard rated",
        )
        self.policy = TaxPolicyVersion.objects.create(
            business=self.business,
            version=1,
            jurisdiction_code="FR",
            effective_from=datetime(2027, 1, 1, tzinfo=timezone.utc),
            change_reason="Initial policy configuration",
            created_by=self.owner,
        )

    def test_profile_requires_explicit_normalized_jurisdiction(self):
        with self.assertRaises(ValidationError):
            TaxProfile.objects.create(
                business=self.business,
                jurisdiction_code="fr",
                configured_by=self.owner,
            )

        profile = TaxProfile.objects.create(
            business=self.business,
            jurisdiction_code="FR",
            configured_by=self.owner,
        )
        self.assertEqual(profile.jurisdiction_code, "FR")
        self.assertEqual(profile.revision, 1)

    @skipUnless(connection.vendor == "postgresql", "Requires PostgreSQL trigger enforcement")
    @skipUnless(connection.vendor == "postgresql", "Requires PostgreSQL trigger enforcement")
    def test_profile_jurisdiction_change_requires_next_revision_and_cannot_move_tenants(self):
        profile = TaxProfile.objects.create(
            business=self.business,
            jurisdiction_code="FR",
            configured_by=self.owner,
        )

        profile.jurisdiction_code = "US-CA"
        with self.assertRaises(ValidationError):
            profile.save()

        profile.refresh_from_db()
        profile.jurisdiction_code = "US-CA"
        profile.revision = 2
        profile.save()
        self.assertEqual(profile.revision, 2)

        with self.assertRaises(IntegrityError), transaction.atomic():
            TaxProfile.objects.filter(pk=profile.pk).update(jurisdiction_code="DE")

        with self.assertRaises(DatabaseError), transaction.atomic():
            TaxProfile.objects.filter(pk=profile.pk).update(business=self.other_business)

    def test_category_code_and_business_are_immutable(self):
        self.category.display_name = "Updated label"
        self.category.save(update_fields=["display_name", "updated_at"])

        self.category.code = "REDUCED"
        with self.assertRaises(ValidationError):
            self.category.save()

        with self.assertRaises(DatabaseError), transaction.atomic():
            TaxCategory.objects.filter(pk=self.category.pk).update(code="REDUCED")

    @skipUnless(connection.vendor == "postgresql", "Requires PostgreSQL trigger enforcement")
    def test_tax_treatment_requires_same_business(self):
        foreign_category = TaxCategory.objects.create(
            business=self.other_business,
            code="FOREIGN",
            display_name="Foreign category",
        )
        with self.assertRaises(ValidationError):
            TaxTreatment.objects.create(
                policy_version=self.policy,
                tax_category=foreign_category,
                order_type=TaxTreatment.OrderType.DINE_IN,
                treatment_kind=TaxTreatment.Kind.TAXABLE,
                rate=Decimal("0.200000"),
                rounding_mode=TaxTreatment.RoundingMode.HALF_UP,
                rounding_precision=2,
            )

        with self.assertRaises(IntegrityError), transaction.atomic():
            TaxTreatment.objects.bulk_create([TaxTreatment(
                policy_version=self.policy,
                tax_category=foreign_category,
                order_type=TaxTreatment.OrderType.DINE_IN,
                treatment_kind=TaxTreatment.Kind.TAXABLE,
                rate=Decimal("0.200000"),
                rounding_mode=TaxTreatment.RoundingMode.HALF_UP,
                rounding_precision=2,
            )])

    def test_treatment_key_is_unique_and_taxable_rate_is_required(self):
        values = {
            "policy_version": self.policy,
            "tax_category": self.category,
            "order_type": TaxTreatment.OrderType.DINE_IN,
            "treatment_kind": TaxTreatment.Kind.TAXABLE,
            "rate": Decimal("0.200000"),
            "rounding_mode": TaxTreatment.RoundingMode.HALF_UP,
            "rounding_precision": 2,
        }
        TaxTreatment.objects.create(**values)
        with self.assertRaises(IntegrityError), transaction.atomic():
            TaxTreatment.objects.bulk_create([TaxTreatment(**values)])

        values["order_type"] = TaxTreatment.OrderType.DELIVERY
        values["rate"] = None
        with self.assertRaises(ValidationError):
            TaxTreatment.objects.create(**values)

    def test_explicit_exemption_requires_null_rate_and_rounding_configuration(self):
        treatment = TaxTreatment.objects.create(
            policy_version=self.policy,
            tax_category=self.category,
            order_type=TaxTreatment.OrderType.TAKEAWAY,
            treatment_kind=TaxTreatment.Kind.EXEMPT,
            rate=None,
            rounding_mode=TaxTreatment.RoundingMode.HALF_EVEN,
            rounding_precision=2,
        )
        self.assertEqual(treatment.treatment_kind, TaxTreatment.Kind.EXEMPT)
        self.assertIsNone(treatment.rate)

    @skipUnless(connection.vendor == "postgresql", "Requires PostgreSQL trigger enforcement")
    def test_category_and_policy_versions_are_retained(self):
        with self.assertRaises(ValidationError):
            self.category.delete()
        with self.assertRaises(DatabaseError), transaction.atomic():
            TaxCategory.objects.filter(pk=self.category.pk).delete()

        with self.assertRaises(ValidationError):
            self.policy.delete()
        with self.assertRaises(DatabaseError), transaction.atomic():
            TaxPolicyVersion.objects.filter(pk=self.policy.pk).delete()

    @skipUnless(connection.vendor == "postgresql", "Requires PostgreSQL trigger enforcement")
    def test_published_policy_and_treatments_are_immutable(self):
        treatment = TaxTreatment.objects.create(
            policy_version=self.policy,
            tax_category=self.category,
            order_type=TaxTreatment.OrderType.DINE_IN,
            treatment_kind=TaxTreatment.Kind.TAXABLE,
            rate=Decimal("0.200000"),
            rounding_mode=TaxTreatment.RoundingMode.HALF_UP,
            rounding_precision=2,
        )
        published_at = datetime(2026, 12, 23, tzinfo=timezone.utc)
        TaxPolicyVersion.objects.filter(pk=self.policy.pk).update(
            status=TaxPolicyVersion.Status.PUBLISHED,
            published_by=self.owner,
            published_at=published_at,
        )

        with self.assertRaises(ValidationError):
            self.policy.jurisdiction_code = "DE"
            self.policy.save()

        with self.assertRaises(DatabaseError), transaction.atomic():
            TaxTreatment.objects.filter(pk=treatment.pk).update(
                rate=Decimal("0.190000")
            )

        with self.assertRaises(DatabaseError), transaction.atomic():
            TaxPolicyVersion.objects.filter(pk=self.policy.pk).update(
                jurisdiction_code="DE"
            )

    @skipUnless(connection.vendor == "postgresql", "Requires PostgreSQL trigger enforcement")
    def test_menu_item_tax_category_must_match_business(self):
        menu = Menu.objects.create(
            business=self.business,
            name="Main menu",
            category="Food",
        )
        foreign_category = TaxCategory.objects.create(
            business=self.other_business,
            code="OTHER",
            display_name="Other category",
        )
        item = MenuItem.objects.create(
            business=self.business,
            menu=menu,
            name="Soup",
            price=Decimal("12.00"),
        )
        self.assertIsNone(item.tax_category_id)

        with self.assertRaises(IntegrityError), transaction.atomic():
            MenuItem.objects.filter(pk=item.pk).update(
                tax_category=foreign_category
            )

        item.tax_category = self.category
        item.save(update_fields=["tax_category"])
        item.refresh_from_db()
        self.assertEqual(item.tax_category_id, self.category.pk)
