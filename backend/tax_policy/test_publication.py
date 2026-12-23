from datetime import datetime, timedelta, timezone
from decimal import Decimal
from unittest.mock import patch

from django.test import TestCase

from capabilities.confirmation import ConfirmationEvidenceService
from capabilities.types import ActorContext, ActorType, TenantContext, payload_digest

from accounts.models import Business, User
from accounts.services.business_service import BusinessService
from tax_policy.application.draft_lifecycle import (
    CreateTaxPolicyDraft,
    ValidateTaxPolicyDraft,
)
from tax_policy.application.publication import (
    ExecuteTaxPolicyConfirmation,
    PrepareTaxPolicyConfirmation,
    TaxPolicyConfirmationError,
)
from tax_policy.infrastructure.django.draft_repository import DjangoTaxPolicyDraftRepository
from tax_policy.infrastructure.django.publication_repository import (
    DjangoTaxPolicyPublicationRepository,
)
from tax_policy.models import (
    TaxCategory,
    TaxPolicyAuditEvent,
    TaxPolicyConfirmationChallenge,
    TaxPolicyVersion,
    TaxProfile,
    TaxTreatment,
)


class TaxPolicyPublicationConfirmationTests(TestCase):
    def setUp(self):
        self.now = datetime(2026, 12, 23, 12, tzinfo=timezone.utc)
        self.owner = User.objects.create_user(
            email="publication-owner@example.test", password="not-real", name="Owner",
            number="publication-owner",
        )
        self.other = User.objects.create_user(
            email="publication-other@example.test", password="not-real", name="Other",
            number="publication-other",
        )
        self.business = BusinessService.create_business(self.owner, "Publication Cafe")
        TaxProfile.objects.create(
            business=self.business, jurisdiction_code="DE", configured_by=self.owner
        )
        self.category = TaxCategory.objects.create(
            business=self.business, code="STANDARD", display_name="Standard"
        )
        self.repository = DjangoTaxPolicyPublicationRepository()
        self.prepare = PrepareTaxPolicyConfirmation(self.repository)
        self.execute = ExecuteTaxPolicyConfirmation(self.repository)
        created = CreateTaxPolicyDraft(DjangoTaxPolicyDraftRepository()).execute(
            business_id=self.business.pk,
            actor_id=self.owner.pk,
            effective_from=datetime(2027, 1, 1, tzinfo=timezone.utc),
            change_reason="Initial policy",
        )
        self.policy_id = created.policy_version_id
        for order_type in ("dine_in", "takeaway", "delivery"):
            TaxTreatment.objects.create(
                policy_version_id=self.policy_id,
                tax_category=self.category,
                order_type=order_type,
                treatment_kind=TaxTreatment.Kind.TAXABLE,
                rate=Decimal("0.190000"),
                rounding_mode=TaxTreatment.RoundingMode.HALF_UP,
                rounding_precision=2,
            )
        self.validation = ValidateTaxPolicyDraft(DjangoTaxPolicyDraftRepository()).execute(
            business_id=self.business.pk,
            policy_version_id=self.policy_id,
            expected_revision=1,
        )
        self.assertTrue(self.validation.valid)

    def _prepare_publish(self, key="publish-1"):
        return self.prepare.execute(
            business_id=self.business.pk,
            policy_version_id=self.policy_id,
            actor_id=self.owner.pk,
            action="publish",
            expected_revision=1,
            expected_digest=self.validation.content_digest,
            idempotency_key=key,
            now=self.now,
        )

    def test_prepare_does_not_publish_and_execution_requires_exact_actor_and_key(self):
        prepared = self._prepare_publish()
        policy = TaxPolicyVersion.objects.get(pk=self.policy_id)
        self.assertEqual(policy.status, TaxPolicyVersion.Status.DRAFT)
        self.assertEqual(TaxPolicyConfirmationChallenge.objects.count(), 1)

        with self.assertRaises(TaxPolicyConfirmationError):
            self.execute.execute(
                business_id=self.business.pk, actor_id=self.other.pk,
                action="publish", confirmation_id=prepared.confirmation_id,
                now=self.now,
            )
        with self.assertRaises(TaxPolicyConfirmationError):
            self.execute.execute(
                business_id=self.business.pk, actor_id=self.owner.pk,
                action="publish", confirmation_id=prepared.confirmation_id + 999,
                now=self.now,
            )

    def test_publish_consumes_challenge_and_is_idempotently_replayable(self):
        prepared = self._prepare_publish()
        first = self.execute.execute(
            business_id=self.business.pk, actor_id=self.owner.pk,
            action="publish", confirmation_id=prepared.confirmation_id,
            now=self.now,
        )
        replay = self.execute.execute(
            business_id=self.business.pk, actor_id=self.owner.pk,
            action="publish", confirmation_id=prepared.confirmation_id,
            now=self.now + timedelta(seconds=1),
        )
        policy = TaxPolicyVersion.objects.get(pk=self.policy_id)
        self.assertEqual(first.status, TaxPolicyVersion.Status.PUBLISHED)
        self.assertFalse(first.replayed)
        self.assertTrue(replay.replayed)
        self.assertEqual(policy.content_digest, self.validation.content_digest)
        self.assertEqual(
            TaxPolicyAuditEvent.objects.filter(
                policy_version=policy,
                event_type=TaxPolicyAuditEvent.EventType.PUBLISHED,
            ).count(),
            1,
        )

    def test_eathub_confirmation_persists_only_internal_reference_not_secret(self):
        prepared = self._prepare_publish()
        actor = ActorContext(
            actor_type=ActorType.RESTAURANT_MEMBER,
            actor_id=str(self.owner.pk),
            permissions=frozenset({"tax.policy.publish"}),
        )
        tenant = TenantContext(business_id=str(self.business.pk))
        payload = {
            "action": "publish",
            "confirmation_id": prepared.confirmation_id,
        }
        with patch("capabilities.confirmation.timezone.now", return_value=self.now):
            locator, confirmation = ConfirmationEvidenceService().issue(
                capability_id="tax_policy.execute_lifecycle_confirmation",
                version="1.0.0",
                input_digest=payload_digest(payload),
                execution_payload=payload,
                actor=actor,
                tenant=tenant,
            )
        self.assertTrue(locator)
        domain_intent = TaxPolicyConfirmationChallenge.objects.get(
            pk=prepared.confirmation_id
        )
        self.assertLessEqual(confirmation.expires_at, domain_intent.expires_at)
        self.assertEqual(confirmation.execution_payload, payload)
        self.assertNotIn("challenge", confirmation.execution_payload)
        self.assertEqual(
            confirmation.operation_summary,
            {
                "title": "Publish Tax Policy",
                "policy_version": 1,
                "jurisdiction": "DE",
                "effective_from": "2027-01-01T00:00:00+00:00",
                "effective_to": None,
            },
        )

    def test_expired_challenge_cannot_publish(self):
        prepared = self._prepare_publish()
        with self.assertRaisesMessage(TaxPolicyConfirmationError, "expired"):
            self.execute.execute(
                business_id=self.business.pk, actor_id=self.owner.pk,
                action="publish", confirmation_id=prepared.confirmation_id,
                now=self.now + timedelta(minutes=6),
            )
        self.assertEqual(
            TaxPolicyVersion.objects.get(pk=self.policy_id).status,
            TaxPolicyVersion.Status.DRAFT,
        )

    def test_changed_draft_digest_invalidates_prepared_challenge(self):
        prepared = self._prepare_publish()
        self.category.display_name = "Renamed after validation"
        self.category.save()
        with self.assertRaisesMessage(Exception, "digest changed"):
            self.execute.execute(
                business_id=self.business.pk, actor_id=self.owner.pk,
                action="publish", confirmation_id=prepared.confirmation_id,
                now=self.now,
            )
        self.assertEqual(
            TaxPolicyVersion.objects.get(pk=self.policy_id).status,
            TaxPolicyVersion.Status.DRAFT,
        )

    def test_structurally_incomplete_draft_cannot_prepare_publication(self):
        TaxTreatment.objects.filter(
            policy_version_id=self.policy_id, order_type="delivery"
        ).delete()
        with self.assertRaisesMessage(Exception, "structurally valid"):
            self._prepare_publish(key="incomplete")

    def test_retirement_requires_explicit_boundary_and_records_audit(self):
        prepared = self._prepare_publish()
        self.execute.execute(
            business_id=self.business.pk, actor_id=self.owner.pk,
            action="publish", confirmation_id=prepared.confirmation_id,
            now=self.now,
        )
        policy = TaxPolicyVersion.objects.get(pk=self.policy_id)
        retirement_at = datetime(2027, 2, 1, tzinfo=timezone.utc)
        retirement = self.prepare.execute(
            business_id=self.business.pk,
            policy_version_id=self.policy_id,
            actor_id=self.owner.pk,
            action="retire",
            expected_revision=policy.revision,
            expected_digest=policy.content_digest,
            idempotency_key="retire-1",
            now=self.now + timedelta(minutes=1),
            requested_effective_to=retirement_at,
        )
        result = self.execute.execute(
            business_id=self.business.pk, actor_id=self.owner.pk,
            action="retire", confirmation_id=retirement.confirmation_id,
            now=self.now + timedelta(minutes=2),
        )
        policy.refresh_from_db()
        self.assertEqual(result.status, TaxPolicyVersion.Status.RETIRED)
        self.assertEqual(policy.effective_to, retirement_at)
        self.assertIsNotNone(policy.retired_at)
        self.assertTrue(
            TaxPolicyAuditEvent.objects.filter(
                policy_version=policy,
                event_type=TaxPolicyAuditEvent.EventType.RETIRED,
            ).exists()
        )

    def test_audit_failure_rolls_back_lifecycle_and_challenge_consumption(self):
        prepared = self._prepare_publish()
        with patch.object(
            TaxPolicyAuditEvent.objects, "create",
            side_effect=RuntimeError("audit unavailable"),
        ):
            with self.assertRaisesMessage(RuntimeError, "audit unavailable"):
                self.execute.execute(
                    business_id=self.business.pk, actor_id=self.owner.pk,
                    action="publish", confirmation_id=prepared.confirmation_id,
                    now=self.now,
                )
        policy = TaxPolicyVersion.objects.get(pk=self.policy_id)
        challenge = TaxPolicyConfirmationChallenge.objects.get()
        self.assertEqual(policy.status, TaxPolicyVersion.Status.DRAFT)
        self.assertIsNone(challenge.consumed_at)
        self.assertIsNone(challenge.result)
