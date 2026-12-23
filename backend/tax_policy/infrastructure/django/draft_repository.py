from django.db import transaction
from django.db.models import Max

from accounts.models import Business
from tax_policy.application.draft_lifecycle import (
    CreatedTaxPolicyDraft,
    TaxPolicyBusinessNotFoundError,
    TaxProfileNotConfiguredError,
)
from tax_policy.models import (
    TaxCategory,
    TaxPolicyAuditEvent,
    TaxPolicyVersion,
    TaxProfile,
    TaxTreatment,
)


class DjangoTaxPolicyDraftRepository:
    """PostgreSQL adapter; Business row lock serializes version allocation and policy writes."""

    @transaction.atomic
    def create_draft(
        self, *, business_id: int, actor_id: int,
        effective_from, change_reason: str,
    ) -> CreatedTaxPolicyDraft:
        business = (
            Business.objects.select_for_update(of=("self",))
            .filter(pk=business_id).first()
        )
        if business is None:
            raise TaxPolicyBusinessNotFoundError()
        profile = TaxProfile.objects.filter(business_id=business_id).first()
        if profile is None:
            raise TaxProfileNotConfiguredError()

        last_version = (
            TaxPolicyVersion.objects.filter(business_id=business_id)
            .aggregate(value=Max("version"))["value"] or 0
        )
        policy = TaxPolicyVersion.objects.create(
            business=business,
            version=last_version + 1,
            jurisdiction_code=profile.jurisdiction_code,
            effective_from=effective_from,
            change_reason=change_reason,
            created_by_id=actor_id,
        )
        TaxPolicyAuditEvent.objects.create(
            business=business,
            policy_version=policy,
            actor_id=actor_id,
            event_type=TaxPolicyAuditEvent.EventType.DRAFT_CREATED,
            revision=policy.revision,
            details={
                "version": policy.version,
                "jurisdiction_code": policy.jurisdiction_code,
                "effective_from": policy.effective_from.isoformat(),
            },
        )
        return CreatedTaxPolicyDraft(
            policy_version_id=policy.pk,
            business_id=business_id,
            version=policy.version,
            revision=policy.revision,
            jurisdiction_code=policy.jurisdiction_code,
            effective_from=policy.effective_from,
        )

    @transaction.atomic
    def get_draft_snapshot(
        self, *, business_id: int, policy_version_id: int
    ) -> dict | None:
        _business = Business.objects.select_for_update(of=("self",)).filter(pk=business_id).first()
        if _business is None:
            return None
        policy = (
            TaxPolicyVersion.objects.filter(
                pk=policy_version_id, business_id=business_id
            ).first()
        )
        if policy is None:
            return None
        profile = TaxProfile.objects.filter(business_id=business_id).first()
        categories = list(
            TaxCategory.objects.filter(
                business_id=business_id, is_active=True
            ).order_by("code", "pk").values("id", "code", "display_name")
        )
        treatments = list(
            TaxTreatment.objects.filter(policy_version=policy)
            .order_by("tax_category_id", "order_type", "pk")
            .values(
                "tax_category_id", "order_type", "treatment_kind", "rate",
                "rounding_mode", "rounding_precision",
            )
        )
        for item in treatments:
            item["category_id"] = item.pop("tax_category_id")
            if item["rate"] is not None:
                item["rate"] = format(item["rate"], "f")
        return {
            "status": policy.status,
            "version": policy.version,
            "revision": policy.revision,
            "jurisdiction_code": policy.jurisdiction_code,
            "profile_jurisdiction": profile.jurisdiction_code if profile else None,
            "effective_from": policy.effective_from.isoformat(),
            "effective_to": policy.effective_to.isoformat() if policy.effective_to else None,
            "categories": categories,
            "treatments": treatments,
        }
