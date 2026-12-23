from django.db import connection, transaction
from django.db.models import Q

from tax_policy.models import TaxCategory, TaxPolicyVersion, TaxTreatment


class DjangoTaxPolicyResolutionRepository:
    """Consistent read adapter coordinated with published-interval writers."""

    @transaction.atomic
    def resolve_snapshot(
        self, *, business_id: int, jurisdiction_code: str,
        as_of, category_ids: tuple[int, ...], order_type: str,
    ) -> dict:
        if connection.vendor == "postgresql":
            lock_scope = f"{business_id}:{jurisdiction_code}"
            with connection.cursor() as cursor:
                cursor.execute(
                    "SELECT pg_advisory_xact_lock_shared(hashtextextended(%s, 0))",
                    [lock_scope],
                )

        policies = list(
            TaxPolicyVersion.objects.filter(
                business_id=business_id,
                jurisdiction_code=jurisdiction_code,
                status=TaxPolicyVersion.Status.PUBLISHED,
                effective_from__lte=as_of,
            )
            .filter(Q(effective_to__isnull=True) | Q(effective_to__gt=as_of))
            .order_by("id")
            .values(
                "id", "business_id", "version", "jurisdiction_code",
                "revision", "content_digest", "effective_from", "effective_to",
            )
        )
        if len(policies) != 1:
            return {
                "policies": policies,
                "active_category_ids": [],
                "treatments": [],
            }

        active_category_ids = list(
            TaxCategory.objects.filter(
                business_id=business_id,
                is_active=True,
                pk__in=category_ids,
            ).order_by("pk").values_list("pk", flat=True)
        )
        treatments = list(
            TaxTreatment.objects.filter(
                policy_version_id=policies[0]["id"],
                tax_category_id__in=category_ids,
                tax_category__business_id=business_id,
                tax_category__is_active=True,
                order_type=order_type,
            )
            .order_by("tax_category_id")
            .values(
                "tax_category_id", "treatment_kind", "rate",
                "rounding_mode", "rounding_precision",
            )
        )
        for item in treatments:
            item["category_id"] = item.pop("tax_category_id")
            if item["rate"] is not None:
                item["rate"] = format(item["rate"], "f")
        return {
            "policies": policies,
            "active_category_ids": active_category_ids,
            "treatments": treatments,
        }
