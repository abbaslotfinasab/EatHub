from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Protocol


class InvalidTaxPolicyDraftUpdateError(Exception):
    """The replacement draft content is invalid."""


@dataclass(frozen=True)
class TaxTreatmentInput:
    category_id: int
    order_type: str
    treatment_kind: str
    rate: str | None
    rounding_mode: str
    rounding_precision: int


@dataclass(frozen=True)
class UpdatedTaxPolicyDraft:
    policy_version_id: int
    business_id: int
    version: int
    revision: int
    effective_from: str
    effective_to: str | None
    change_reason: str


class TaxPolicyDraftUpdateRepository(Protocol):
    def replace_draft(
        self, *, business_id: int, policy_version_id: int, actor_id: int,
        expected_revision: int, effective_from, effective_to,
        change_reason: str, treatments: tuple[TaxTreatmentInput, ...],
    ) -> UpdatedTaxPolicyDraft: ...


class UpdateTaxPolicyDraft:
    """Complete-replacement draft update with optimistic revision control."""

    ORDER_TYPES = frozenset(("dine_in", "takeaway", "delivery"))
    TREATMENT_KINDS = frozenset(("taxable", "exempt"))
    ROUNDING_MODES = frozenset((
        "ROUND_HALF_UP", "ROUND_HALF_EVEN", "ROUND_HALF_DOWN",
        "ROUND_UP", "ROUND_DOWN", "ROUND_CEILING", "ROUND_FLOOR",
        "ROUND_05UP",
    ))

    def __init__(self, repository: TaxPolicyDraftUpdateRepository) -> None:
        self._repository = repository

    def execute(
        self, *, business_id: int, policy_version_id: int, actor_id: int,
        expected_revision: int, effective_from, effective_to,
        change_reason: str, treatments: list[dict],
    ) -> UpdatedTaxPolicyDraft:
        if not isinstance(expected_revision, int) or isinstance(expected_revision, bool) or expected_revision < 1:
            raise InvalidTaxPolicyDraftUpdateError("expected_revision must be a positive integer.")
        if effective_from is None or not hasattr(effective_from, "utcoffset") or effective_from.utcoffset() is None:
            raise InvalidTaxPolicyDraftUpdateError("effective_from must include a timezone.")
        if effective_to is not None:
            if not hasattr(effective_to, "utcoffset") or effective_to.utcoffset() is None or effective_to <= effective_from:
                raise InvalidTaxPolicyDraftUpdateError("effective_to must be timezone-aware and later than effective_from.")
        if not isinstance(change_reason, str) or not change_reason.strip() or len(change_reason.strip()) > 500:
            raise InvalidTaxPolicyDraftUpdateError("change_reason must contain 1 to 500 characters.")
        if not isinstance(treatments, list) or not treatments:
            raise InvalidTaxPolicyDraftUpdateError("A complete non-empty treatments replacement is required.")

        normalized = []
        seen = set()
        for item in treatments:
            if not isinstance(item, dict) or set(item) != {
                "category_id", "order_type", "treatment_kind", "rate",
                "rounding_mode", "rounding_precision",
            }:
                raise InvalidTaxPolicyDraftUpdateError("Each treatment must use the exact supported fields.")
            category_id = item["category_id"]
            if not isinstance(category_id, int) or isinstance(category_id, bool) or category_id < 1:
                raise InvalidTaxPolicyDraftUpdateError("category_id must be a positive integer.")
            order_type = item["order_type"]
            kind = item["treatment_kind"]
            mode = item["rounding_mode"]
            precision = item["rounding_precision"]
            if not isinstance(order_type, str) or not isinstance(kind, str) or not isinstance(mode, str):
                raise InvalidTaxPolicyDraftUpdateError("Treatment enum values must be strings.")
            if order_type not in self.ORDER_TYPES or kind not in self.TREATMENT_KINDS or mode not in self.ROUNDING_MODES:
                raise InvalidTaxPolicyDraftUpdateError("Unsupported treatment order type, kind or rounding mode.")
            if not isinstance(precision, int) or isinstance(precision, bool) or not 0 <= precision <= 6:
                raise InvalidTaxPolicyDraftUpdateError("rounding_precision must be between 0 and 6.")
            rate = item["rate"]
            if kind == "taxable":
                if not isinstance(rate, str) or not rate or len(rate) > 32:
                    raise InvalidTaxPolicyDraftUpdateError("Taxable treatment requires a decimal rate string.")
                try:
                    parsed_rate = Decimal(rate)
                except (InvalidOperation, ValueError):
                    raise InvalidTaxPolicyDraftUpdateError("rate must be a valid decimal string.")
                if (
                    not parsed_rate.is_finite()
                    or parsed_rate < 0
                    or parsed_rate.as_tuple().exponent < -6
                    or len(parsed_rate.as_tuple().digits) > 9
                    or (parsed_rate != 0 and parsed_rate.adjusted() > 2)
                ):
                    raise InvalidTaxPolicyDraftUpdateError("rate must be finite, non-negative and have at most six decimal places.")
                rate = format(parsed_rate, "f")
            elif rate is not None:
                raise InvalidTaxPolicyDraftUpdateError("Explicitly exempt treatment must have a null rate.")
            key = (category_id, order_type)
            if key in seen:
                raise InvalidTaxPolicyDraftUpdateError("Duplicate category/order-type treatment.")
            seen.add(key)
            normalized.append(TaxTreatmentInput(
                category_id=category_id, order_type=order_type,
                treatment_kind=kind, rate=rate,
                rounding_mode=mode, rounding_precision=precision,
            ))
        return self._repository.replace_draft(
            business_id=business_id, policy_version_id=policy_version_id,
            actor_id=actor_id, expected_revision=expected_revision,
            effective_from=effective_from, effective_to=effective_to,
            change_reason=change_reason.strip(), treatments=tuple(normalized),
        )
