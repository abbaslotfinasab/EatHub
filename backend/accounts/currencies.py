"""Supported ISO 4217 currencies and their standard minor-unit exponents.

This registry is intentionally explicit and server-owned. Adding a currency is
a reviewed product/financial change, not a free-form three-letter code.
"""
from __future__ import annotations

# ISO 4217 active codes supported by the initial EatHub configuration flow.
# Exponents follow the ISO 4217 minor-unit definition.
CURRENCY_MINOR_UNITS = {
    "AED": 2, "AUD": 2, "BHD": 3, "BRL": 2, "CAD": 2,
    "CHF": 2, "CNY": 2, "CZK": 2, "DKK": 2, "EGP": 2,
    "EUR": 2, "GBP": 2, "HKD": 2, "HUF": 2, "IDR": 2,
    "INR": 2, "IQD": 3, "IRR": 2, "JOD": 3, "JPY": 0,
    "KRW": 0, "KWD": 3, "MYR": 2, "MXN": 2, "NOK": 2,
    "NZD": 2, "OMR": 3, "PHP": 2, "PKR": 2, "PLN": 2,
    "QAR": 2, "SAR": 2, "SEK": 2, "SGD": 2, "THB": 2,
    "TRY": 2, "TWD": 2, "USD": 2, "VND": 0, "ZAR": 2,
}


class UnsupportedCurrencyError(ValueError):
    """Raised when a currency is not in EatHub's supported ISO 4217 registry."""


def validate_currency_code(value: str) -> str:
    if type(value) is not str or value not in CURRENCY_MINOR_UNITS:
        raise UnsupportedCurrencyError("Choose a currency supported by EatHub.")
    return value


def currency_minor_units(value: str) -> int:
    return CURRENCY_MINOR_UNITS[validate_currency_code(value)]
