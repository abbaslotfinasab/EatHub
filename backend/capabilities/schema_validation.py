from __future__ import annotations

from typing import Any, Mapping, Protocol

from jsonschema import Draft202012Validator

from capabilities.types import CapabilityError


class SchemaValidator(Protocol):
    def validate(self, instance: Mapping[str, Any], schema: Mapping[str, Any]) -> None: ...


class JsonSchema202012Validator:
    """Validates canonical DTOs without leaking submitted values into error details."""

    def validate(self, instance: Mapping[str, Any], schema: Mapping[str, Any]) -> None:
        Draft202012Validator.check_schema(dict(schema))
        validator = Draft202012Validator(dict(schema))
        errors = sorted(validator.iter_errors(instance), key=lambda error: list(error.absolute_path))
        if not errors:
            return
        details = tuple(
            {
                "field": ".".join(str(part) for part in error.absolute_path) or "$",
                "code": str(error.validator or "INVALID"),
                "message": "Invalid or missing value.",
            }
            for error in errors[:50]
        )
        raise CapabilityError(
            "VALIDATION_ERROR",
            "The capability payload does not match its contract.",
            details=details,
        )
