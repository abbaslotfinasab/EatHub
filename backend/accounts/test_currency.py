from unittest import TestCase

from django.core.exceptions import ValidationError

from accounts.currency import validate_iso_4217_currency


class ISO4217CurrencyValidationTests(TestCase):
    def test_accepts_current_standard_codes(self):
        for code in ("GBP", "USD", "EUR", "JPY", "AED", "XAF", "XXX"):
            with self.subTest(code=code):
                self.assertIsNone(validate_iso_4217_currency(code))

    def test_rejects_unknown_or_noncanonical_codes(self):
        for code in ("ZZZ", "gbp", "GB", "USDT", "", None):
            with self.subTest(code=code):
                with self.assertRaises(ValidationError):
                    validate_iso_4217_currency(code)
