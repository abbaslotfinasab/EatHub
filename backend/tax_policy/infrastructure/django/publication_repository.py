"""Transactional Django adapter for Tax Policy publication/retirement confirmation."""
import hashlib
import json
import secrets
from datetime import datetime

from django.db import IntegrityError, transaction

from accounts.models import Business, Membership
from tax_policy.application.publication import (
    ExecutedTaxPolicyConfirmation,
    PreparedTaxPolicyConfirmation,
    TaxPolicyConfirmationConflictError,
    TaxPolicyConfirmationError,
)
from tax_policy.models import (
    TaxCategory,
    TaxProfile,
    TaxPolicyAuditEvent,
    TaxPolicyConfirmationChallenge,
    TaxPolicyVersion,
    TaxTreatment,
)


def _draft_digest(policy) -> str:
    profile = TaxProfile.objects.select_for_update().filter(business_id=policy.business_id).first()
    if profile is None or profile.jurisdiction_code != policy.jurisdiction_code:
        raise TaxPolicyConfirmationConflictError(
            "The Business tax profile is missing or no longer matches the draft jurisdiction."
        )
    categories = list(
        TaxCategory.objects.select_for_update().filter(
            business_id=policy.business_id, is_active=True
        ).order_by("code", "pk")
        .values("id", "code", "display_name")
    )
    treatments = list(
        TaxTreatment.objects.select_for_update().filter(policy_version=policy)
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
    category_ids = {item["id"] for item in categories}
    coverage = {(item["category_id"], item["order_type"]) for item in treatments}
    required = {
        (category_id, order_type)
        for category_id in category_ids
        for order_type in ("dine_in", "takeaway", "delivery")
    }
    if not category_ids or coverage != required:
        raise TaxPolicyConfirmationConflictError(
            "The draft is not structurally valid for every active category and order type."
        )
    canonical = {
        "business_id": policy.business_id,
        "version": policy.version,
        "revision": policy.revision,
        "jurisdiction_code": policy.jurisdiction_code,
        "effective_from": policy.effective_from.isoformat(),
        "effective_to": policy.effective_to.isoformat() if policy.effective_to else None,
        "categories": categories,
        "treatments": treatments,
    }
    encoded = json.dumps(canonical, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode()
    return hashlib.sha256(encoded).hexdigest()


class DjangoTaxPolicyPublicationRepository:
    @transaction.atomic
    def prepare_confirmation(
        self, *, business_id, policy_version_id, actor_id, action,
        expected_revision, expected_digest, idempotency_key_digest,
        requested_effective_to, now, expires_at,
    ):
        business = Business.objects.select_for_update(of=("self",)).filter(pk=business_id).first()
        if business is None:
            raise TaxPolicyConfirmationError("Business not found.")
        if not Membership.objects.filter(
            business_id=business_id, user_id=actor_id, user__is_active=True, is_active=True,
            role__business_id=business_id,
            role__role_permissions__permission__code="tax.policy.publish",
        ).exists():
            raise TaxPolicyConfirmationError("Actor lacks tax.policy.publish permission for this Business.")
        policy = TaxPolicyVersion.objects.select_for_update().filter(
            pk=policy_version_id, business_id=business_id
        ).first()
        if policy is None:
            raise TaxPolicyConfirmationError("Tax Policy version not found in this Business.")
        if policy.revision != expected_revision:
            raise TaxPolicyConfirmationConflictError("The policy revision has changed.")

        if action == TaxPolicyConfirmationChallenge.Action.PUBLISH:
            if policy.status != TaxPolicyVersion.Status.DRAFT:
                raise TaxPolicyConfirmationConflictError("Only a draft policy can be published.")
            if _draft_digest(policy) != expected_digest:
                raise TaxPolicyConfirmationConflictError("The validated draft digest is stale.")
            if policy.effective_to is not None and policy.effective_to <= policy.effective_from:
                raise TaxPolicyConfirmationError("The draft effective interval is invalid.")
        else:
            if policy.status != TaxPolicyVersion.Status.PUBLISHED:
                raise TaxPolicyConfirmationConflictError("Only a published policy can be retired.")
            if policy.content_digest != expected_digest:
                raise TaxPolicyConfirmationConflictError("The published policy digest has changed.")
            if requested_effective_to <= policy.effective_from:
                raise TaxPolicyConfirmationError("Retirement boundary must follow effective_from.")
            if policy.effective_to is not None and requested_effective_to > policy.effective_to:
                raise TaxPolicyConfirmationError("Retirement cannot extend the published policy interval.")

        # The row primary key is an opaque reference, not authorization.
        # Human approval is represented only by the separate authenticated
        # EatHub ConfirmationChallenge consumed by DjangoConfirmationExecutor.
        internal_nonce = secrets.token_urlsafe(32)
        try:
            challenge = TaxPolicyConfirmationChallenge.objects.create(
                business=business, policy_version=policy, actor_id=actor_id,
                action=action, expected_revision=expected_revision,
                expected_digest=expected_digest,
                challenge_digest=hashlib.sha256(internal_nonce.encode()).hexdigest(),
                idempotency_key_digest=idempotency_key_digest,
                requested_effective_to=requested_effective_to,
                expires_at=expires_at,
            )
        except IntegrityError as exc:
            raise TaxPolicyConfirmationConflictError(
                "This idempotency key has already prepared a challenge; use the original response or a new key."
            ) from exc
        return PreparedTaxPolicyConfirmation(
            confirmation_id=challenge.pk,
            action=action,
            policy_version_id=policy.pk,
            expires_at=challenge.expires_at,
        )

    @transaction.atomic
    def execute_confirmation(
        self, *, business_id, actor_id, action, confirmation_id, now,
    ):
        business = Business.objects.select_for_update(of=("self",)).filter(pk=business_id).first()
        if business is None:
            raise TaxPolicyConfirmationError("Business not found.")
        if not Membership.objects.filter(
            business_id=business_id, user_id=actor_id, user__is_active=True, is_active=True,
            role__role_permissions__permission__code="tax.policy.publish",
        ).exists():
            raise TaxPolicyConfirmationError("Actor lacks tax.policy.publish permission for this Business.")
        challenge = TaxPolicyConfirmationChallenge.objects.select_for_update().filter(
            pk=confirmation_id,
            business_id=business_id,
            actor_id=actor_id,
            action=action,
        ).first()
        if challenge is None:
            raise TaxPolicyConfirmationError("Confirmation challenge not found.")
        if challenge.consumed_at is not None:
            result = challenge.result
            return ExecutedTaxPolicyConfirmation(
                policy_version_id=result["policy_version_id"],
                business_id=business_id, action=action, status=result["status"],
                revision=result["revision"],
                effective_from=datetime.fromisoformat(result["effective_from"]),
                effective_to=(
                    datetime.fromisoformat(result["effective_to"])
                    if result["effective_to"] else None
                ),
                replayed=True,
            )
        if challenge.expires_at <= now:
            raise TaxPolicyConfirmationError("Confirmation challenge has expired.")
        if challenge.actor_id != actor_id:
            raise TaxPolicyConfirmationError("Confirmation challenge belongs to another actor.")

        policy = TaxPolicyVersion.objects.select_for_update().get(
            pk=challenge.policy_version_id, business_id=business_id
        )
        if policy.revision != challenge.expected_revision:
            raise TaxPolicyConfirmationConflictError("The policy revision changed after confirmation was prepared.")

        if action == TaxPolicyConfirmationChallenge.Action.PUBLISH:
            if policy.status != TaxPolicyVersion.Status.DRAFT:
                raise TaxPolicyConfirmationConflictError("Only a draft policy can be published.")
            digest = _draft_digest(policy)
            if digest != challenge.expected_digest:
                raise TaxPolicyConfirmationConflictError("The validated draft digest changed after confirmation was prepared.")

            # Close only a predecessor that currently covers the new start.
            # Do not backfill gaps or silently reorder a future published policy.
            predecessor = TaxPolicyVersion.objects.select_for_update().filter(
                business_id=business_id,
                jurisdiction_code=policy.jurisdiction_code,
                status=TaxPolicyVersion.Status.PUBLISHED,
                effective_from__lt=policy.effective_from,
            ).filter(
                models_q_effective_after(policy.effective_from)
            ).order_by("-effective_from", "-pk").first()
            if predecessor is not None:
                predecessor.effective_to = policy.effective_from
                predecessor.save(update_fields=("effective_to", "updated_at"))
                TaxPolicyAuditEvent.objects.create(
                    business=business, policy_version=predecessor,
                    actor_id=actor_id,
                    event_type=TaxPolicyAuditEvent.EventType.SUPERSEDED,
                    revision=predecessor.revision,
                    content_digest=predecessor.content_digest,
                    details={
                        "effective_to": policy.effective_from.isoformat(),
                        "superseded_by_policy_version_id": policy.pk,
                    },
                )

            policy.content_digest = digest
            policy.status = TaxPolicyVersion.Status.PUBLISHED
            policy.published_by_id = actor_id
            policy.published_at = now
            policy.save(update_fields=(
                "content_digest", "status", "published_by", "published_at", "updated_at",
            ))
            event_type = TaxPolicyAuditEvent.EventType.PUBLISHED
            details = {
                "effective_from": policy.effective_from.isoformat(),
                "effective_to": policy.effective_to.isoformat() if policy.effective_to else None,
                "superseded_policy_version_id": predecessor.pk if predecessor else None,
                "content_digest": digest,
            }
        else:
            if policy.status != TaxPolicyVersion.Status.PUBLISHED:
                raise TaxPolicyConfirmationConflictError("Only a published policy can be retired.")
            if policy.content_digest != challenge.expected_digest:
                raise TaxPolicyConfirmationConflictError("The published policy digest changed.")
            effective_to = challenge.requested_effective_to
            if effective_to <= policy.effective_from:
                raise TaxPolicyConfirmationError("Retirement boundary must follow effective_from.")
            if policy.effective_to is not None and effective_to > policy.effective_to:
                raise TaxPolicyConfirmationError("Retirement cannot extend the published policy interval.")
            policy.effective_to = effective_to
            policy.status = TaxPolicyVersion.Status.RETIRED
            policy.retired_at = now
            policy.save(update_fields=("effective_to", "status", "retired_at", "updated_at"))
            event_type = TaxPolicyAuditEvent.EventType.RETIRED
            details = {
                "effective_to": effective_to.isoformat(),
                "content_digest": policy.content_digest,
            }

        TaxPolicyAuditEvent.objects.create(
            business=business, policy_version=policy, actor_id=actor_id,
            event_type=event_type, revision=policy.revision,
            content_digest=policy.content_digest, details=details,
        )
        result = {
            "policy_version_id": policy.pk,
            "status": policy.status,
            "revision": policy.revision,
            "effective_from": policy.effective_from.isoformat(),
            "effective_to": policy.effective_to.isoformat() if policy.effective_to else None,
        }
        challenge.consumed_at = now
        challenge.result = result
        challenge.save(update_fields=("consumed_at", "result"))
        return ExecutedTaxPolicyConfirmation(
            policy_version_id=policy.pk, business_id=business_id,
            action=action, status=policy.status, revision=policy.revision,
            effective_from=policy.effective_from, effective_to=policy.effective_to,
        )


def models_q_effective_after(instant):
    from django.db.models import Q
    return Q(effective_to__isnull=True) | Q(effective_to__gt=instant)
