from django.core.exceptions import ValidationError
from django.db import transaction

from accounts.models import Business
from tax_policy.application.draft_lifecycle import (
    TaxPolicyBusinessNotFoundError,
    TaxPolicyDraftConflictError,
    TaxPolicyDraftNotFoundError,
)
from tax_policy.application.draft_update import UpdatedTaxPolicyDraft
from tax_policy.models import (
    TaxCategory,
    TaxPolicyAuditEvent,
    TaxPolicyVersion,
    TaxTreatment,
)


class DjangoTaxPolicyDraftUpdateRepository:
    """Transactional adapter for complete draft replacement."""

    @transaction.atomic
    def replace_draft(
        self, *, business_id: int, policy_version_id: int, actor_id: int,
        expected_revision: int, effective_from, effective_to,
        change_reason: str, treatments,
    ) -> UpdatedTaxPolicyDraft:
        business = (
            Business.objects.select_for_update(of=("self",))
            .filter(pk=business_id).first()
        )
        if business is None:
            raise TaxPolicyBusinessNotFoundError()
        policy = (
            TaxPolicyVersion.objects.select_for_update()
            .filter(pk=policy_version_id, business_id=business_id).first()
        )
        if policy is None:
            raise TaxPolicyDraftNotFoundError()
        if policy.status != TaxPolicyVersion.Status.DRAFT:
            raise TaxPolicyDraftConflictError("Only draft policy versions can be updated.")
        if policy.revision != expected_revision:
            raise TaxPolicyDraftConflictError("The draft revision has changed.")

        category_ids = {item.category_id for item in treatments}
        categories = {
            category.pk: category
            for category in TaxCategory.objects.filter(
                business_id=business_id, is_active=True, pk__in=category_ids
            )
        }
        if set(categories) != category_ids:
            raise TaxPolicyDraftConflictError(
                "Every treatment category must be active and belong to this Business."
            )

        try:
            policy.effective_from = effective_from
            policy.effective_to = effective_to
            policy.change_reason = change_reason
            policy.revision += 1
            policy.content_digest = ""
            policy.save(update_fields=(
                "effective_from", "effective_to", "change_reason",
                "revision", "content_digest", "updated_at",
            ))
            TaxTreatment.objects.filter(policy_version=policy).delete()
            for item in treatments:
                treatment = TaxTreatment(
                    policy_version=policy,
                    tax_category=categories[item.category_id],
                    order_type=item.order_type,
                    treatment_kind=item.treatment_kind,
                    rate=item.rate,
                    rounding_mode=item.rounding_mode,
                    rounding_precision=item.rounding_precision,
                )
                treatment.full_clean()
                treatment.save()
            TaxPolicyAuditEvent.objects.create(
                business=business,
                policy_version=policy,
                actor_id=actor_id,
                event_type=TaxPolicyAuditEvent.EventType.DRAFT_UPDATED,
                revision=policy.revision,
                content_digest="",
                details={
                    "revision": policy.revision,
                    "effective_from": policy.effective_from.isoformat(),
                    "effective_to": policy.effective_to.isoformat() if policy.effective_to else None,
                    "treatment_count": len(treatments),
                    "change_reason": change_reason,
                },
            )
        except ValidationError as exc:
            raise TaxPolicyDraftConflictError(str(exc)) from exc

        return UpdatedTaxPolicyDraft(
            policy_version_id=policy.pk,
            business_id=business_id,
            version=policy.version,
            revision=policy.revision,
            effective_from=policy.effective_from.isoformat(),
            effective_to=policy.effective_to.isoformat() if policy.effective_to else None,
            change_reason=policy.change_reason,
        )
