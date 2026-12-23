from dataclasses import dataclass
from datetime import datetime
from typing import Protocol


class TaxPolicyResolutionInputError(Exception):
    """The policy resolution request is malformed."""


class PublishedTaxPolicyNotFoundError(Exception):
    """No published policy covers the requested instant."""


class PublishedTaxPolicyAmbiguousError(Exception):
    """More than one published policy covers the requested instant."""


class TaxPolicyCategoryUnavailableError(Exception):
    """A requested category is missing, inactive or outside the Business."""


class TaxTreatmentUnavailableError(Exception):
    """The selected policy has no explicit treatment for a requested category/order type."""


class PublishedTaxPolicyIncompleteError(Exception):
    """A published policy is missing immutable validation evidence."""


@dataclass(frozen=True)
class ResolvedTaxTreatment:
    category_id: int
    order_type: str
    treatment_kind: str
    rate: str | None
    rounding_mode: str
    rounding_precision: int


@dataclass(frozen=True)
class ResolvedTaxPolicy:
    policy_version_id: int
    business_id: int
    version: int
    jurisdiction_code: str
    revision: int
    content_digest: str
    effective_from: datetime
    effective_to: datetime | None
    treatments: tuple[ResolvedTaxTreatment, ...]


class TaxPolicyResolutionRepository(Protocol):
    def resolve_snapshot(
        self, *, business_id: int, jurisdiction_code: str,
        as_of: datetime, category_ids: tuple[int, ...], order_type: str,
    ) -> dict: ...


class ResolvePublishedTaxPolicy:
    """Resolve exactly one published policy; gaps and incomplete treatment fail closed."""

    ORDER_TYPES = frozenset(("dine_in", "takeaway", "delivery"))
    MAX_CATEGORIES = 500

    def __init__(self, repository: TaxPolicyResolutionRepository) -> None:
        self._repository = repository

    def execute(
        self, *, business_id: int, jurisdiction_code: str,
        as_of: datetime, category_ids: list[int] | tuple[int, ...],
        order_type: str,
    ) -> ResolvedTaxPolicy:
        if not isinstance(business_id, int) or isinstance(business_id, bool) or business_id < 1:
            raise TaxPolicyResolutionInputError("business_id must be a positive integer.")
        if not isinstance(jurisdiction_code, str) or not jurisdiction_code:
            raise TaxPolicyResolutionInputError("An explicit jurisdiction_code is required.")
        if not isinstance(as_of, datetime) or as_of.utcoffset() is None:
            raise TaxPolicyResolutionInputError("as_of must be timezone-aware.")
        if not isinstance(order_type, str) or order_type not in self.ORDER_TYPES:
            raise TaxPolicyResolutionInputError("Unsupported concrete order_type.")
        if not isinstance(category_ids, (list, tuple)) or not category_ids:
            raise TaxPolicyResolutionInputError("At least one tax category is required.")
        if len(category_ids) > self.MAX_CATEGORIES:
            raise TaxPolicyResolutionInputError("Too many tax categories were requested.")
        if any(not isinstance(value, int) or isinstance(value, bool) or value < 1 for value in category_ids):
            raise TaxPolicyResolutionInputError("category_ids must contain positive integers.")
        if len(set(category_ids)) != len(category_ids):
            raise TaxPolicyResolutionInputError("category_ids must be unique.")

        snapshot = self._repository.resolve_snapshot(
            business_id=business_id,
            jurisdiction_code=jurisdiction_code,
            as_of=as_of,
            category_ids=tuple(category_ids),
            order_type=order_type,
        )
        matches = snapshot["policies"]
        if not matches:
            raise PublishedTaxPolicyNotFoundError()
        if len(matches) != 1:
            raise PublishedTaxPolicyAmbiguousError()
        policy = matches[0]
        digest = policy["content_digest"]
        if not isinstance(digest, str) or len(digest) != 64 or any(
            char not in "0123456789abcdef" for char in digest
        ):
            raise PublishedTaxPolicyIncompleteError("Published policy has no valid content digest.")

        categories = set(snapshot["active_category_ids"])
        if categories != set(category_ids):
            raise TaxPolicyCategoryUnavailableError()
        treatments_by_category = {
            item["category_id"]: item for item in snapshot["treatments"]
        }
        if set(treatments_by_category) != set(category_ids):
            raise TaxTreatmentUnavailableError()

        treatments = tuple(
            ResolvedTaxTreatment(
                category_id=category_id,
                order_type=order_type,
                treatment_kind=treatments_by_category[category_id]["treatment_kind"],
                rate=treatments_by_category[category_id]["rate"],
                rounding_mode=treatments_by_category[category_id]["rounding_mode"],
                rounding_precision=treatments_by_category[category_id]["rounding_precision"],
            )
            for category_id in category_ids
        )
        return ResolvedTaxPolicy(
            policy_version_id=policy["id"],
            business_id=business_id,
            version=policy["version"],
            jurisdiction_code=policy["jurisdiction_code"],
            revision=policy["revision"],
            content_digest=digest,
            effective_from=policy["effective_from"],
            effective_to=policy["effective_to"],
            treatments=treatments,
        )
