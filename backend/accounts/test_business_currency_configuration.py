from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.test import TestCase

from accounts.currencies import (
    CURRENCY_MINOR_UNITS,
    UnsupportedCurrencyError,
    currency_minor_units,
)
from accounts.models import Business


class BusinessCurrencyConfigurationTests(TestCase):
    def make_business(self):
        return Business.objects.create(name="Currency Test", slug="currency-test")

    def test_existing_business_can_remain_unconfigured(self):
        business = self.make_business()
        self.assertEqual(business.currency_code, "")

    def test_supported_currency_is_saved_and_minor_unit_metadata_is_available(self):
        business = self.make_business()
        business.currency_code = "EUR"
        business.save(update_fields=("currency_code", "updated_at"))
        business.refresh_from_db()
        self.assertEqual(business.currency_code, "EUR")
        self.assertEqual(currency_minor_units("EUR"), 2)
        self.assertEqual(currency_minor_units("JPY"), 0)
        self.assertEqual(currency_minor_units("BHD"), 3)

    def test_unsupported_currency_is_rejected_by_model(self):
        business = self.make_business()
        business.currency_code = "ZZZ"
        with self.assertRaises(ValidationError):
            business.save(update_fields=("currency_code", "updated_at"))

    def test_queryset_update_cannot_bypass_authorized_currency_service(self):
        business = self.make_business()
        with self.assertRaises(ValidationError):
            Business.objects.filter(pk=business.pk).update(currency_code="EUR")

    def test_queryset_bulk_update_cannot_bypass_authorized_currency_service(self):
        business = self.make_business()
        business.currency_code = "EUR"
        with self.assertRaises(ValidationError):
            Business.objects.bulk_update([business], ["currency_code"])

    def test_database_constraint_rejects_unsupported_bulk_insert(self):
        business = Business(name="Invalid Currency", slug="invalid-currency", currency_code="ZZZ")
        with self.assertRaises(IntegrityError), transaction.atomic():
            Business.objects.bulk_create([business])

    def test_registry_is_explicit_and_contains_only_three_letter_codes(self):
        self.assertTrue(CURRENCY_MINOR_UNITS)
        self.assertTrue(all(len(code) == 3 and code.isupper() for code in CURRENCY_MINOR_UNITS))
        with self.assertRaises(UnsupportedCurrencyError):
            currency_minor_units("ZZZ")
