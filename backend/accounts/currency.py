"""Authoritative ISO 4217 currency-code validation."""

from django.core.exceptions import ValidationError
from pycountry import currencies


def validate_iso_4217_currency(value: str) -> None:
    if not isinstance(value, str) or len(value) != 3 or value != value.upper():
        raise ValidationError("Use a valid uppercase ISO 4217 currency code.")
    if currencies.get(alpha_3=value) is None:
        raise ValidationError("Unknown ISO 4217 currency code.")
