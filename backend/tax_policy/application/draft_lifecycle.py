from dataclasses import dataclass
from datetime import datetime
from typing import Protocol

from django.utils import timezone

from tax_policy.models import TaxPolicyVersion


class TaxPolicyBusinessNotFoundError(Exception):
    """The requested Business does not exist."""


class TaxProfileNotConfiguredError(Exception):
    """A Business must have an explicit jurisdiction before drafting policy."""


class InvalidTaxPolicyDraftError(Exception):
    """The supplied draft metadata is invalid."""


class TaxPolicyDraftNotFoundError(Exception):
    """The requested draft does not exist in the authorized tenant."""


class TaxPolicyDraftConflictError(Exception):
    """The draft is no longer editable or its revision has changed."""


@dataclass(frozen=True)
class CreatedTaxPolicyDraft:
    policy_version_id: int
    business_id: int
    version: int
    revision: int
    jurisdiction_code: str
    effective_from: datetime


class TaxPolicyDraftRepository(Protocol):
    def create_draft(
        self, *, business_id: int, actor_id: int,
        effective_from: datetime, change_reason: str,
    ) -> CreatedTaxPolicyDraft: ...


class CreateTaxPolicyDraft:
    """Create the next Business-local draft through the canonical application boundary."""

    def __init__(self, repository: TaxPolicyDraftRepository) -> None:
        self._repository = repository

    def execute(
        self, *, business_id: int, actor_id: int,
        effective_from: datetime, change_reason: str,
    ) -> CreatedTaxPolicyDraft:
        if not timezone.is_aware(effective_from):
            raise InvalidTaxPolicyDraftError("effective_from must include a timezone.")
        if not isinstance(change_reason, str) or not change_reason.strip():
            raise InvalidTaxPolicyDraftError("A non-empty change_reason is required.")
        if len(change_reason.strip()) > 500:
            raise InvalidTaxPolicyDraftError("change_reason cannot exceed 500 characters.")
        return self._repository.create_draft(
            business_id=business_id,
            actor_id=actor_id,
            effective_from=effective_from,
            change_reason=change_reason.strip(),
        )


@dataclass(frozen=True)
class TaxPolicyDraftValidation:
    valid: bool
    policy_version_id: int
    business_id: int
    version: int
    revision: int
    content_digest: str | None
    errors: tuple[str, ...]


class TaxPolicyDraftValidationRepository(Protocol):
    def get_draft_snapshot(self, *, business_id: int, policy_version_id: int) -> dict | None: ...


class ValidateTaxPolicyDraft:
    """Read-only structural validation; never publishes or makes a policy quote-resolvable."""

    ORDER_TYPES = ("dine_in", "takeaway", "delivery")

    def __init__(self, repository: TaxPolicyDraftValidationRepository) -> None:
        self._repository = repository

    def execute(
        self, *, business_id: int, policy_version_id: int,
        expected_revision: int,
    ) -> TaxPolicyDraftValidation:
        snapshot = self._repository.get_draft_snapshot(
            business_id=business_id, policy_version_id=policy_version_id
        )
        if snapshot is None:
            raise TaxPolicyDraftNotFoundError()
        if snapshot["status"] != TaxPolicyVersion.Status.DRAFT:
            raise TaxPolicyDraftConflictError("Only draft policy versions can be validated.")
        if snapshot["revision"] != expected_revision:
            raise TaxPolicyDraftConflictError("The draft revision has changed.")

        errors: list[str] = []
        if snapshot["profile_jurisdiction"] is None:
            errors.append("The Business tax profile is not configured.")
        elif snapshot["profile_jurisdiction"] != snapshot["jurisdiction_code"]:
            errors.append("The draft jurisdiction no longer matches the Business tax profile.")
        if not snapshot["categories"]:
            errors.append("At least one active tax category is required.")

        category_ids = {item["id"] for item in snapshot["categories"]}
        coverage = {(item["category_id"], item["order_type"]) for item in snapshot["treatments"]}
        for category in snapshot["categories"]:
            for order_type in self.ORDER_TYPES:
                if (category["id"], order_type) not in coverage:
                    errors.append(
                        f"Category {category['code']} has no explicit {order_type} treatment."
                    )
        for treatment in snapshot["treatments"]:
            if treatment["category_id"] not in category_ids:
                errors.append("A treatment references an inactive or foreign category.")

        if errors:
            return TaxPolicyDraftValidation(
                valid=False, policy_version_id=policy_version_id,
                business_id=business_id, version=snapshot["version"],
                revision=snapshot["revision"], content_digest=None,
                errors=tuple(errors),
            )

        import hashlib
        import json
        canonical = {
            "business_id": business_id,
            "version": snapshot["version"],
            "revision": snapshot["revision"],
            "jurisdiction_code": snapshot["jurisdiction_code"],
            "effective_from": snapshot["effective_from"],
            "effective_to": snapshot["effective_to"],
            "categories": snapshot["categories"],
            "treatments": snapshot["treatments"],
        }
        encoded = json.dumps(
            canonical, sort_keys=True, separators=(",", ":"), ensure_ascii=True
        ).encode("utf-8")
        digest = hashlib.sha256(encoded).hexdigest()
        return TaxPolicyDraftValidation(
            valid=True, policy_version_id=policy_version_id,
            business_id=business_id, version=snapshot["version"],
            revision=snapshot["revision"], content_digest=digest, errors=(),
        )
