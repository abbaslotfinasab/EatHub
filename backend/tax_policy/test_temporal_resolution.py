from datetime import datetime, timezone
from decimal import Decimal
from unittest import skipUnless

from django.db import IntegrityError, connection, transaction
from django.test import TestCase

from accounts.models import Business, User
from tax_policy.application.resolution import (
    PublishedTaxPolicyIncompleteError,
    PublishedTaxPolicyNotFoundError,
    ResolvePublishedTaxPolicy,
    TaxPolicyCategoryUnavailableError,
    TaxPolicyResolutionInputError,
    TaxTreatmentUnavailableError,
)
from tax_policy.infrastructure.django.resolution_repository import (
    DjangoTaxPolicyResolutionRepository,
)
from tax_policy.models import TaxCategory, TaxPolicyVersion, TaxProfile, TaxTreatment


class PublishedPolicyIntervalGuardTests(TestCase):
    def setUp(self):
        self.owner = User.objects.create_user(
            email="interval-owner@example.test", password="not-real", name="Owner"
        )
        self.business = Business.objects.create(name="Interval Cafe")
        TaxProfile.objects.create(
            business=self.business, jurisdiction_code="DE", configured_by=self.owner
        )

    def _published(self, *, version, start, end=None, jurisdiction="DE", business=None):
        return TaxPolicyVersion.objects.create(
            business=business or self.business,
            version=version,
            jurisdiction_code=jurisdiction,
            status=TaxPolicyVersion.Status.PUBLISHED,
            effective_from=datetime.fromisoformat(start).replace(tzinfo=timezone.utc),
            effective_to=(
                datetime.fromisoformat(end).replace(tzinfo=timezone.utc)
                if end else None
            ),
            revision=1,
            content_digest="a" * 64,
            change_reason=f"Published interval {version}",
            created_by=self.owner,
            published_by=self.owner,
            published_at=datetime(2026, 12, 1, tzinfo=timezone.utc),
        )

    @skipUnless(connection.vendor == "postgresql", "Requires PostgreSQL interval trigger")
    def test_overlapping_published_intervals_for_same_business_and_jurisdiction_fail(self):
        self._published(version=1, start="2027-01-01T00:00:00", end="2027-03-01T00:00:00")
        with self.assertRaises(IntegrityError), transaction.atomic():
            self._published(version=2, start="2027-02-01T00:00:00")

    @skipUnless(connection.vendor == "postgresql", "Requires PostgreSQL interval trigger")
    def test_adjacent_half_open_intervals_are_allowed(self):
        self._published(version=1, start="2027-01-01T00:00:00", end="2027-03-01T00:00:00")
        successor = self._published(version=2, start="2027-03-01T00:00:00")
        self.assertEqual(successor.status, TaxPolicyVersion.Status.PUBLISHED)

    @skipUnless(connection.vendor == "postgresql", "Requires PostgreSQL interval trigger")
    def test_overlap_in_another_jurisdiction_is_independent(self):
        self._published(version=1, start="2027-01-01T00:00:00", jurisdiction="DE")
        other = self._published(version=2, start="2027-01-01T00:00:00", jurisdiction="FR")
        self.assertEqual(other.jurisdiction_code, "FR")

    @skipUnless(connection.vendor == "postgresql", "Requires PostgreSQL interval trigger")
    def test_overlap_in_another_business_is_independent(self):
        other_business = Business.objects.create(name="Other Interval Cafe")
        other = self._published(
            version=1, start="2027-01-01T00:00:00", business=other_business
        )
        self.assertEqual(other.business_id, other_business.pk)

    @skipUnless(connection.vendor == "postgresql", "Requires PostgreSQL interval trigger")
    def test_draft_intervals_do_not_reserve_or_conflict_with_published_windows(self):
        TaxPolicyVersion.objects.create(
            business=self.business, version=1, jurisdiction_code="DE",
            effective_from=datetime(2027, 1, 1, tzinfo=timezone.utc),
            change_reason="Draft only", created_by=self.owner,
        )
        published = self._published(version=2, start="2027-01-01T00:00:00")
        self.assertEqual(published.status, TaxPolicyVersion.Status.PUBLISHED)


class PublishedPolicyResolutionTests(TestCase):
    def setUp(self):
        self.owner = User.objects.create_user(
            email="resolver-owner@example.test", password="not-real", name="Owner"
        )
        self.business = Business.objects.create(name="Resolver Cafe")
        TaxProfile.objects.create(
            business=self.business, jurisdiction_code="DE", configured_by=self.owner
        )
        self.category = TaxCategory.objects.create(
            business=self.business, code="STANDARD", display_name="Standard"
        )
        self.repository = DjangoTaxPolicyResolutionRepository()
        self.use_case = ResolvePublishedTaxPolicy(self.repository)
        self.start = datetime(2027, 1, 1, tzinfo=timezone.utc)
        self.end = datetime(2027, 2, 1, tzinfo=timezone.utc)

    def _published(self, *, start=None, end=None, digest=None, version=1):
        return TaxPolicyVersion.objects.create(
            business=self.business,
            version=version,
            jurisdiction_code="DE",
            status=TaxPolicyVersion.Status.PUBLISHED,
            effective_from=start or self.start,
            effective_to=end,
            revision=1,
            content_digest=digest if digest is not None else "b" * 64,
            change_reason="Resolver fixture",
            created_by=self.owner,
            published_by=self.owner,
            published_at=datetime(2026, 12, 1, tzinfo=timezone.utc),
        )

    def _published_with_treatment(self, *, digest=None, category=None):
        policy = TaxPolicyVersion.objects.create(
            business=self.business,
            version=1,
            jurisdiction_code="DE",
            effective_from=self.start,
            effective_to=None,
            revision=1,
            change_reason="Resolver fixture",
            created_by=self.owner,
        )
        self._treatment(policy, category=category)
        TaxPolicyVersion.objects.filter(pk=policy.pk).update(
            status=TaxPolicyVersion.Status.PUBLISHED,
            content_digest=digest if digest is not None else "b" * 64,
            published_by=self.owner,
            published_at=datetime(2026, 12, 1, tzinfo=timezone.utc),
        )
        policy.refresh_from_db()
        return policy

    def _treatment(self, policy, *, category=None):
        return TaxTreatment.objects.create(
            policy_version=policy,
            tax_category=category or self.category,
            order_type="dine_in",
            treatment_kind=TaxTreatment.Kind.TAXABLE,
            rate=Decimal("0.190000"),
            rounding_mode=TaxTreatment.RoundingMode.HALF_UP,
            rounding_precision=2,
        )

    def _resolve(self, at, category_ids=None):
        return self.use_case.execute(
            business_id=self.business.pk,
            jurisdiction_code="DE",
            as_of=at,
            category_ids=category_ids if category_ids is not None else [self.category.pk],
            order_type="dine_in",
        )

    def test_resolves_exactly_one_policy_and_explicit_treatment(self):
        policy = self._published_with_treatment()
        result = self._resolve(datetime(2027, 1, 15, tzinfo=timezone.utc))
        self.assertEqual(result.policy_version_id, policy.pk)
        self.assertEqual(result.content_digest, "b" * 64)
        self.assertEqual(result.treatments[0].rate, "0.190000")

    def test_half_open_end_boundary_does_not_match_predecessor(self):
        self._published(end=self.end)
        with self.assertRaises(PublishedTaxPolicyNotFoundError):
            self._resolve(self.end)

    def test_gap_fails_closed(self):
        self._published(start=datetime(2027, 2, 1, tzinfo=timezone.utc))
        with self.assertRaises(PublishedTaxPolicyNotFoundError):
            self._resolve(datetime(2027, 1, 15, tzinfo=timezone.utc))

    def test_missing_explicit_treatment_fails_closed(self):
        self._published()
        with self.assertRaises(TaxTreatmentUnavailableError):
            self._resolve(self.start)

    def test_inactive_or_foreign_category_fails_closed(self):
        policy = self._published_with_treatment()
        self.category.is_active = False
        self.category.save()
        with self.assertRaises(TaxPolicyCategoryUnavailableError):
            self._resolve(self.start)

    def test_missing_content_digest_fails_closed(self):
        policy = self._published_with_treatment(digest="")
        with self.assertRaises(PublishedTaxPolicyIncompleteError):
            self._resolve(self.start)

    def test_wrong_jurisdiction_fails_closed(self):
        policy = self._published_with_treatment()
        with self.assertRaises(PublishedTaxPolicyNotFoundError):
            self.use_case.execute(
                business_id=self.business.pk,
                jurisdiction_code="FR",
                as_of=self.start,
                category_ids=[self.category.pk],
                order_type="dine_in",
            )

    def test_naive_timestamp_and_duplicate_category_ids_are_rejected(self):
        with self.assertRaises(TaxPolicyResolutionInputError):
            self._resolve(datetime(2027, 1, 15))
        with self.assertRaises(TaxPolicyResolutionInputError):
            self._resolve(self.start, [self.category.pk, self.category.pk])

    def test_empty_category_list_is_not_silently_defaulted(self):
        with self.assertRaises(TaxPolicyResolutionInputError):
            self._resolve(self.start, [])
