from datetime import datetime, timezone
from decimal import Decimal
from unittest import skipUnless
from unittest.mock import patch

from django.core.exceptions import ValidationError
from django.db import DatabaseError, IntegrityError, connection, transaction

from django.test import TestCase

from accounts.models import Business, User
from tax_policy.application.draft_lifecycle import (
    CreateTaxPolicyDraft,
    InvalidTaxPolicyDraftError,
    TaxPolicyBusinessNotFoundError,
    TaxPolicyDraftConflictError,
    TaxPolicyDraftNotFoundError,
    TaxProfileNotConfiguredError,
    ValidateTaxPolicyDraft,
)
from tax_policy.application.draft_update import (
    InvalidTaxPolicyDraftUpdateError,
    UpdateTaxPolicyDraft,
)
from tax_policy.infrastructure.django.draft_update_repository import (
    DjangoTaxPolicyDraftUpdateRepository,
)
from tax_policy.infrastructure.django.draft_repository import DjangoTaxPolicyDraftRepository
from tax_policy.models import TaxCategory, TaxPolicyAuditEvent, TaxPolicyVersion, TaxProfile, TaxTreatment


class TaxPolicyDraftCreationTests(TestCase):
    def setUp(self):
        self.owner = User.objects.create_user(
            email="draft-owner@example.test", password="not-real", name="Owner"
        )
        self.business = Business.objects.create(name="Draft Cafe")
        self.repository = DjangoTaxPolicyDraftRepository()
        self.use_case = CreateTaxPolicyDraft(self.repository)

    def test_create_allocates_first_version_and_records_audit_atomically(self):
        TaxProfile.objects.create(
            business=self.business, jurisdiction_code="FR", configured_by=self.owner
        )
        result = self.use_case.execute(
            business_id=self.business.pk, actor_id=self.owner.pk,
            effective_from=datetime(2027, 1, 1, tzinfo=timezone.utc),
            change_reason="Initial tax policy",
        )
        self.assertEqual(result.version, 1)
        self.assertEqual(result.jurisdiction_code, "FR")
        event = TaxPolicyAuditEvent.objects.get(policy_version_id=result.policy_version_id)
        self.assertEqual(event.event_type, TaxPolicyAuditEvent.EventType.DRAFT_CREATED)
        self.assertEqual(event.actor_id, self.owner.pk)

    def test_audit_failure_rolls_back_draft_creation(self):
        TaxProfile.objects.create(
            business=self.business, jurisdiction_code="FR", configured_by=self.owner
        )
        with patch.object(
            TaxPolicyAuditEvent.objects, "create", side_effect=RuntimeError("audit unavailable")
        ):
            with self.assertRaises(RuntimeError):
                self.use_case.execute(
                    business_id=self.business.pk, actor_id=self.owner.pk,
                    effective_from=datetime(2027, 1, 1, tzinfo=timezone.utc),
                    change_reason="Must roll back",
                )
        self.assertFalse(TaxPolicyVersion.objects.filter(business=self.business).exists())

    def test_version_numbers_are_monotonic_per_business(self):
        TaxProfile.objects.create(
            business=self.business, jurisdiction_code="FR", configured_by=self.owner
        )
        first = self.use_case.execute(
            business_id=self.business.pk, actor_id=self.owner.pk,
            effective_from=datetime(2027, 1, 1, tzinfo=timezone.utc),
            change_reason="First draft",
        )
        second = self.use_case.execute(
            business_id=self.business.pk, actor_id=self.owner.pk,
            effective_from=datetime(2027, 2, 1, tzinfo=timezone.utc),
            change_reason="Second draft",
        )
        self.assertEqual((first.version, second.version), (1, 2))

    def test_business_without_explicit_tax_profile_fails_closed(self):
        with self.assertRaises(TaxProfileNotConfiguredError):
            self.use_case.execute(
                business_id=self.business.pk, actor_id=self.owner.pk,
                effective_from=datetime(2027, 1, 1, tzinfo=timezone.utc),
                change_reason="No inferred jurisdiction",
            )
        self.assertFalse(TaxPolicyVersion.objects.filter(business=self.business).exists())

    def test_naive_effective_time_and_blank_reason_are_rejected(self):
        with self.assertRaises(InvalidTaxPolicyDraftError):
            self.use_case.execute(
                business_id=self.business.pk, actor_id=self.owner.pk,
                effective_from=datetime(2027, 1, 1),
                change_reason="Reason",
            )
        with self.assertRaises(InvalidTaxPolicyDraftError):
            self.use_case.execute(
                business_id=self.business.pk, actor_id=self.owner.pk,
                effective_from=datetime(2027, 1, 1, tzinfo=timezone.utc),
                change_reason="  ",
            )

    def test_missing_business_fails_closed(self):
        with self.assertRaises(TaxPolicyBusinessNotFoundError):
            self.use_case.execute(
                business_id=999999, actor_id=self.owner.pk,
                effective_from=datetime(2027, 1, 1, tzinfo=timezone.utc),
                change_reason="Missing business",
            )


class TaxPolicyDraftValidationTests(TestCase):
    def setUp(self):
        self.owner = User.objects.create_user(
            email="validate-owner@example.test", password="not-real", name="Owner"
        )
        self.business = Business.objects.create(name="Validate Cafe")
        TaxProfile.objects.create(
            business=self.business, jurisdiction_code="FR", configured_by=self.owner
        )
        self.policy = TaxPolicyVersion.objects.create(
            business=self.business, version=1, jurisdiction_code="FR",
            effective_from=datetime(2027, 1, 1, tzinfo=timezone.utc),
            change_reason="Draft", created_by=self.owner,
        )
        self.category = TaxCategory.objects.create(
            business=self.business, code="STANDARD", display_name="Standard"
        )
        self.repository = DjangoTaxPolicyDraftRepository()
        self.use_case = ValidateTaxPolicyDraft(self.repository)

    def _add_complete_treatments(self):
        for order_type in TaxTreatment.OrderType.values:
            TaxTreatment.objects.create(
                policy_version=self.policy, tax_category=self.category,
                order_type=order_type, treatment_kind=TaxTreatment.Kind.TAXABLE,
                rate=Decimal("0.200000"),
                rounding_mode=TaxTreatment.RoundingMode.HALF_UP,
                rounding_precision=2,
            )

    def test_incomplete_coverage_fails_with_actionable_errors(self):
        result = self.use_case.execute(
            business_id=self.business.pk, policy_version_id=self.policy.pk,
            expected_revision=1,
        )
        self.assertFalse(result.valid)
        self.assertIsNone(result.content_digest)
        self.assertTrue(any("dine_in" in error for error in result.errors))

    def test_complete_policy_returns_stable_digest_without_mutating_draft(self):
        self._add_complete_treatments()
        result = self.use_case.execute(
            business_id=self.business.pk, policy_version_id=self.policy.pk,
            expected_revision=1,
        )
        self.assertTrue(result.valid, result.errors)
        self.assertEqual(len(result.content_digest), 64)
        self.policy.refresh_from_db()
        self.assertEqual(self.policy.content_digest, "")
        self.assertEqual(self.policy.revision, 1)

    def test_stale_revision_is_rejected(self):
        with self.assertRaises(TaxPolicyDraftConflictError):
            self.use_case.execute(
                business_id=self.business.pk, policy_version_id=self.policy.pk,
                expected_revision=2,
            )

    def test_foreign_tenant_policy_is_not_disclosed(self):
        other = Business.objects.create(name="Other")
        with self.assertRaises(TaxPolicyDraftNotFoundError):
            self.use_case.execute(
                business_id=other.pk, policy_version_id=self.policy.pk,
                expected_revision=1,
            )

class TaxPolicyAuditAppendOnlyTests(TestCase):
    def setUp(self):
        self.owner = User.objects.create_user(
            email="audit-owner@example.test", password="not-real", name="Owner"
        )
        self.business = Business.objects.create(name="Audit Cafe")
        TaxProfile.objects.create(
            business=self.business, jurisdiction_code="DE", configured_by=self.owner
        )
        self.policy = TaxPolicyVersion.objects.create(
            business=self.business, version=1, jurisdiction_code="DE",
            effective_from=datetime(2027, 1, 1, tzinfo=timezone.utc),
            change_reason="Audit fixture", created_by=self.owner,
        )
        self.event = TaxPolicyAuditEvent.objects.create(
            business=self.business, policy_version=self.policy, actor=self.owner,
            event_type=TaxPolicyAuditEvent.EventType.DRAFT_CREATED,
            revision=1, details={"version": 1},
        )

    def test_model_api_rejects_audit_event_mutation_and_deletion(self):
        with self.assertRaises(ValidationError):
            self.event.save()
        with self.assertRaises(ValidationError):
            self.event.delete()

    @skipUnless(connection.vendor == "postgresql", "Requires PostgreSQL trigger enforcement")
    def test_database_rejects_cross_business_audit_event(self):
        other = Business.objects.create(name="Foreign Audit Business")
        with self.assertRaises(IntegrityError), transaction.atomic():
            TaxPolicyAuditEvent.objects.bulk_create([TaxPolicyAuditEvent(
                business=other,
                policy_version=self.policy,
                actor=self.owner,
                event_type=TaxPolicyAuditEvent.EventType.DRAFT_CREATED,
                revision=1,
            )])

    @skipUnless(connection.vendor == "postgresql", "Requires PostgreSQL trigger enforcement")
    def test_database_rejects_direct_audit_event_update_and_delete(self):
        with self.assertRaises(DatabaseError), transaction.atomic():
            TaxPolicyAuditEvent.objects.filter(pk=self.event.pk).update(
                details={"tampered": True}
            )
        with self.assertRaises(DatabaseError), transaction.atomic():
            TaxPolicyAuditEvent.objects.filter(pk=self.event.pk).delete()


class TaxPolicyDraftUpdateTests(TestCase):
    def setUp(self):
        self.owner = User.objects.create_user(
            email="update-owner@example.test", password="not-real", name="Owner"
        )
        self.business = Business.objects.create(name="Update Cafe")
        TaxProfile.objects.create(
            business=self.business, jurisdiction_code="FR", configured_by=self.owner
        )
        self.policy = TaxPolicyVersion.objects.create(
            business=self.business, version=1, jurisdiction_code="FR",
            effective_from=datetime(2027, 1, 1, tzinfo=timezone.utc),
            change_reason="Initial draft", created_by=self.owner,
        )
        self.category = TaxCategory.objects.create(
            business=self.business, code="STANDARD", display_name="Standard"
        )
        self.use_case = UpdateTaxPolicyDraft(DjangoTaxPolicyDraftUpdateRepository())
        self.treatments = [
            {
                "category_id": self.category.pk,
                "order_type": order_type,
                "treatment_kind": "taxable",
                "rate": "0.200000",
                "rounding_mode": "ROUND_HALF_UP",
                "rounding_precision": 2,
            }
            for order_type in ("dine_in", "takeaway", "delivery")
        ]

    def _execute(self, *, revision=1, treatments=None):
        return self.use_case.execute(
            business_id=self.business.pk,
            policy_version_id=self.policy.pk,
            actor_id=self.owner.pk,
            expected_revision=revision,
            effective_from=datetime(2027, 2, 1, tzinfo=timezone.utc),
            effective_to=None,
            change_reason="Updated tax treatment",
            treatments=self.treatments if treatments is None else treatments,
        )

    def test_complete_replacement_advances_revision_and_records_audit(self):
        TaxTreatment.objects.create(
            policy_version=self.policy, tax_category=self.category,
            order_type="dine_in", treatment_kind="taxable",
            rate=Decimal("0.100000"),
            rounding_mode="ROUND_HALF_UP", rounding_precision=2,
        )
        result = self._execute()
        self.assertEqual(result.revision, 2)
        self.assertEqual(
            set(TaxTreatment.objects.filter(policy_version=self.policy).values_list("order_type", flat=True)),
            {"dine_in", "takeaway", "delivery"},
        )
        self.policy.refresh_from_db()
        self.assertEqual(self.policy.content_digest, "")
        self.assertEqual(self.policy.effective_from, datetime(2027, 2, 1, tzinfo=timezone.utc))
        event = TaxPolicyAuditEvent.objects.get(
            policy_version=self.policy, event_type=TaxPolicyAuditEvent.EventType.DRAFT_UPDATED
        )
        self.assertEqual(event.revision, 2)
        self.assertEqual(event.details["treatment_count"], 3)

    def test_stale_revision_rejects_without_mutation(self):
        with self.assertRaises(TaxPolicyDraftConflictError):
            self._execute(revision=2)
        self.policy.refresh_from_db()
        self.assertEqual(self.policy.revision, 1)
        self.assertFalse(TaxTreatment.objects.filter(policy_version=self.policy).exists())

    def test_foreign_business_category_is_rejected(self):
        other = Business.objects.create(name="Foreign Cafe")
        foreign_category = TaxCategory.objects.create(
            business=other, code="FOREIGN", display_name="Foreign"
        )
        treatments = [dict(item, category_id=foreign_category.pk) for item in self.treatments]
        with self.assertRaises(TaxPolicyDraftConflictError):
            self._execute(treatments=treatments)
        self.policy.refresh_from_db()
        self.assertEqual(self.policy.revision, 1)

    def test_invalid_replacement_shape_is_rejected_before_repository(self):
        malformed = [dict(self.treatments[0], unexpected="value")]
        with self.assertRaises(InvalidTaxPolicyDraftUpdateError):
            self._execute(treatments=malformed)

    def test_audit_failure_rolls_back_policy_and_treatment_replacement(self):
        TaxTreatment.objects.create(
            policy_version=self.policy, tax_category=self.category,
            order_type="dine_in", treatment_kind="taxable",
            rate=Decimal("0.100000"),
            rounding_mode="ROUND_HALF_UP", rounding_precision=2,
        )
        with patch.object(
            TaxPolicyAuditEvent.objects, "create", side_effect=RuntimeError("audit unavailable")
        ):
            with self.assertRaises(RuntimeError):
                self._execute()
        self.policy.refresh_from_db()
        self.assertEqual(self.policy.revision, 1)
        self.assertEqual(
            list(TaxTreatment.objects.filter(policy_version=self.policy).values_list("order_type", flat=True)),
            ["dine_in"],
        )

    def test_non_draft_policy_cannot_be_updated(self):
        self.policy.status = TaxPolicyVersion.Status.PUBLISHED
        self.policy.published_by = self.owner
        self.policy.published_at = datetime(2026, 12, 1, tzinfo=timezone.utc)
        self.policy.save()
        with self.assertRaises(TaxPolicyDraftConflictError):
            self._execute()

    def test_unhashable_or_non_string_treatment_values_are_rejected(self):
        malformed = [dict(self.treatments[0], order_type=[])]
        with self.assertRaises(InvalidTaxPolicyDraftUpdateError):
            self._execute(treatments=malformed)

    def test_rate_precision_and_integer_capacity_match_storage_contract(self):
        for invalid_rate in ("0.1234567", "1000", "1e100"):
            malformed = [dict(item, rate=invalid_rate) for item in self.treatments]
            with self.subTest(rate=invalid_rate):
                with self.assertRaises(InvalidTaxPolicyDraftUpdateError):
                    self._execute(treatments=malformed)

    def test_treatment_count_is_bounded(self):
        oversized = self.treatments * 501
        with self.assertRaises(InvalidTaxPolicyDraftUpdateError):
            self._execute(treatments=oversized)
