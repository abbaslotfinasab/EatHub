import re

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.db.models import F, Q

from accounts.models import Business
from core.models import BaseModel


JURISDICTION_CODE_PATTERN = re.compile(r"^[A-Z]{2}(?:-[A-Z0-9]{1,8}){0,3}$")


class TaxProfile(BaseModel):
    """Explicit Business-owned jurisdiction scope; never inferred from locale or currency."""

    business = models.OneToOneField(
        Business, on_delete=models.PROTECT, related_name="tax_profile"
    )
    jurisdiction_code = models.CharField(max_length=32)
    revision = models.PositiveIntegerField(default=1)
    configured_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="configured_tax_profiles",
    )

    class Meta:
        db_table = "tax_policy_profile"
        constraints = [
            models.CheckConstraint(
                condition=Q(revision__gte=1),
                name="tax_profile_revision_ck",
            ),
            models.CheckConstraint(
                condition=Q(jurisdiction_code__regex=r"^[A-Z]{2}(-[A-Z0-9]{1,8}){0,3}$"),
                name="tax_profile_jurisdiction_norm_ck",
            ),
        ]

    def clean(self):
        super().clean()
        if not JURISDICTION_CODE_PATTERN.fullmatch(self.jurisdiction_code or ""):
            raise ValidationError({
                "jurisdiction_code": (
                    "Use an explicit uppercase jurisdiction code such as FR or US-CA."
                )
            })

    def save(self, *args, **kwargs):
        if self.pk and not self._state.adding:
            previous = type(self).objects.get(pk=self.pk)
            if previous.business_id != self.business_id:
                raise ValidationError("A tax profile cannot move between Businesses.")
            if previous.jurisdiction_code != self.jurisdiction_code:
                if self.revision != previous.revision + 1:
                    raise ValidationError("Changing jurisdiction requires the next profile revision.")
            elif self.revision != previous.revision:
                raise ValidationError("Tax profile revisions must advance only when jurisdiction changes.")
        self.full_clean()
        return super().save(*args, **kwargs)


class TaxCategory(BaseModel):
    """Stable Business-scoped menu tax classification."""

    business = models.ForeignKey(
        Business, on_delete=models.PROTECT, related_name="tax_categories"
    )
    code = models.CharField(max_length=32)
    display_name = models.CharField(max_length=120)
    is_active = models.BooleanField(default=True)

    class Meta:
        db_table = "tax_policy_category"
        ordering = ("code", "pk")
        constraints = [
            models.UniqueConstraint(
                fields=("business", "code"),
                name="tax_category_business_code_uq",
            ),
            models.CheckConstraint(
                condition=~Q(code=""),
                name="tax_category_code_nonempty_ck",
            ),
            models.CheckConstraint(
                condition=Q(code__regex=r"^[A-Z][A-Z0-9_]{0,31}$"),
                name="tax_category_code_format_ck",
            ),
        ]
        indexes = [
            models.Index(
                fields=("business", "is_active", "code"),
                name="tax_category_scope_active_ix",
            ),
        ]

    def clean(self):
        super().clean()
        if not re.fullmatch(r"[A-Z][A-Z0-9_]{0,31}", self.code or ""):
            raise ValidationError({
                "code": "Category code must be uppercase ASCII letters, digits or underscores."
            })
        if not self.display_name or not self.display_name.strip():
            raise ValidationError({"display_name": "A display name is required."})

    def delete(self, *args, **kwargs):
        raise ValidationError("Tax categories are retained; retire them instead of deleting.")

    def save(self, *args, **kwargs):
        if self.pk and not self._state.adding:
            previous = type(self).objects.only("business_id", "code").get(pk=self.pk)
            if previous.business_id != self.business_id or previous.code != self.code:
                raise ValidationError(
                    "Tax category ownership and code are immutable; retire and create a new category."
                )
        self.full_clean()
        return super().save(*args, **kwargs)


class TaxPolicyVersion(BaseModel):
    """Business-local policy version; only drafts may change tax content."""

    class Status(models.TextChoices):
        DRAFT = "draft", "Draft"
        PUBLISHED = "published", "Published"
        RETIRED = "retired", "Retired"

    business = models.ForeignKey(
        Business, on_delete=models.PROTECT, related_name="tax_policy_versions"
    )
    version = models.PositiveIntegerField()
    jurisdiction_code = models.CharField(max_length=32)
    status = models.CharField(
        max_length=16, choices=Status.choices, default=Status.DRAFT
    )
    effective_from = models.DateTimeField()
    effective_to = models.DateTimeField(null=True, blank=True)
    revision = models.PositiveIntegerField(default=1)
    content_digest = models.CharField(max_length=64, blank=True, default="")
    change_reason = models.CharField(max_length=500)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="created_tax_policy_versions",
    )
    published_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="published_tax_policy_versions",
    )
    published_at = models.DateTimeField(null=True, blank=True)
    retired_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "tax_policy_version"
        ordering = ("-version",)
        constraints = [
            models.UniqueConstraint(
                fields=("business", "version"),
                name="tax_policy_business_version_uq",
            ),
            models.CheckConstraint(
                condition=Q(version__gte=1) & Q(revision__gte=1),
                name="tax_policy_version_revision_ck",
            ),
            models.CheckConstraint(
                condition=Q(jurisdiction_code__regex=r"^[A-Z]{2}(-[A-Z0-9]{1,8}){0,3}$"),
                name="tax_policy_jurisdiction_norm_ck",
            ),
            models.CheckConstraint(
                condition=Q(effective_to__isnull=True)
                | Q(effective_to__gt=F("effective_from")),
                name="tax_policy_effective_interval_ck",
            ),
            models.CheckConstraint(
                condition=(
                    Q(
                        status="draft",
                        published_by__isnull=True,
                        published_at__isnull=True,
                        retired_at__isnull=True,
                    )
                    | Q(
                        status="published",
                        published_by__isnull=False,
                        published_at__isnull=False,
                        retired_at__isnull=True,
                    )
                    | Q(
                        status="retired",
                        published_by__isnull=False,
                        published_at__isnull=False,
                        retired_at__isnull=False,
                        effective_to__isnull=False,
                    )
                ),
                name="tax_policy_lifecycle_metadata_ck",
            ),
        ]
        indexes = [
            models.Index(
                fields=("business", "status", "effective_from"),
                name="tax_policy_scope_status_ix",
            ),
        ]

    def clean(self):
        super().clean()
        if not JURISDICTION_CODE_PATTERN.fullmatch(self.jurisdiction_code or ""):
            raise ValidationError({
                "jurisdiction_code": "Use an explicit normalized uppercase jurisdiction code."
            })
        if not self.change_reason or not self.change_reason.strip():
            raise ValidationError({"change_reason": "A change reason is required."})

    def delete(self, *args, **kwargs):
        raise ValidationError("Tax policy versions are retained for audit and historical quote references.")

    def save(self, *args, **kwargs):
        if self.pk and not self._state.adding:
            previous = type(self).objects.get(pk=self.pk)
            if (
                previous.business_id != self.business_id
                or previous.version != self.version
            ):
                raise ValidationError("Tax policy Business ownership and version number are immutable.")
            immutable = (
                "jurisdiction_code",
                "effective_from",
                "revision",
                "content_digest",
                "change_reason",
                "created_by_id",
            )
            if previous.status != self.Status.DRAFT and any(
                getattr(previous, field) != getattr(self, field)
                for field in immutable
            ):
                raise ValidationError(
                    "Published tax policy content is immutable; create a successor version."
                )
            if previous.status == self.Status.RETIRED and (
                previous.status != self.status
                or previous.effective_to != self.effective_to
                or previous.retired_at != self.retired_at
            ):
                raise ValidationError("A retired tax policy version is immutable.")
        self.full_clean()
        return super().save(*args, **kwargs)


class TaxTreatment(BaseModel):
    """One explicit category treatment for one concrete order type and policy version."""

    class OrderType(models.TextChoices):
        DINE_IN = "dine_in", "Dine In"
        TAKEAWAY = "takeaway", "Takeaway"
        DELIVERY = "delivery", "Delivery"

    class Kind(models.TextChoices):
        TAXABLE = "taxable", "Taxable"
        EXEMPT = "exempt", "Explicitly Exempt"

    class RoundingMode(models.TextChoices):
        HALF_UP = "ROUND_HALF_UP", "Half up"
        HALF_EVEN = "ROUND_HALF_EVEN", "Half even"
        HALF_DOWN = "ROUND_HALF_DOWN", "Half down"
        UP = "ROUND_UP", "Away from zero"
        DOWN = "ROUND_DOWN", "Toward zero"
        CEILING = "ROUND_CEILING", "Toward positive infinity"
        FLOOR = "ROUND_FLOOR", "Toward negative infinity"
        FIVE_UP = "ROUND_05UP", "05 up"

    policy_version = models.ForeignKey(
        TaxPolicyVersion, on_delete=models.PROTECT, related_name="treatments"
    )
    tax_category = models.ForeignKey(
        TaxCategory, on_delete=models.PROTECT, related_name="policy_treatments"
    )
    order_type = models.CharField(max_length=20, choices=OrderType.choices)
    treatment_kind = models.CharField(max_length=12, choices=Kind.choices)
    rate = models.DecimalField(
        max_digits=9, decimal_places=6, null=True, blank=True
    )
    rounding_mode = models.CharField(max_length=20, choices=RoundingMode.choices)
    rounding_precision = models.PositiveSmallIntegerField(
        validators=[MinValueValidator(0), MaxValueValidator(6)]
    )

    class Meta:
        db_table = "tax_policy_treatment"
        constraints = [
            models.UniqueConstraint(
                fields=("policy_version", "tax_category", "order_type"),
                name="tax_treatment_resolution_key_uq",
            ),
            models.CheckConstraint(
                condition=(
                    Q(treatment_kind="taxable", rate__isnull=False, rate__gte=0)
                    | Q(treatment_kind="exempt", rate__isnull=True)
                ),
                name="tax_treatment_kind_rate_ck",
            ),
            models.CheckConstraint(
                condition=Q(rounding_precision__gte=0)
                & Q(rounding_precision__lte=6),
                name="tax_treatment_rounding_precision_ck",
            ),
            models.CheckConstraint(
                condition=Q(order_type__in=("dine_in", "takeaway", "delivery")),
                name="tax_treatment_order_type_ck",
            ),
            models.CheckConstraint(
                condition=Q(treatment_kind__in=("taxable", "exempt")),
                name="tax_treatment_kind_ck",
            ),
            models.CheckConstraint(
                condition=Q(rounding_mode__in=(
                    "ROUND_HALF_UP", "ROUND_HALF_EVEN", "ROUND_HALF_DOWN",
                    "ROUND_UP", "ROUND_DOWN", "ROUND_CEILING", "ROUND_FLOOR",
                    "ROUND_05UP",
                )),
                name="tax_treatment_rounding_mode_ck",
            ),
        ]
        indexes = [
            models.Index(
                fields=("policy_version", "order_type"),
                name="tax_treatment_policy_order_ix",
            ),
        ]

    def clean(self):
        super().clean()
        if (
            self.policy_version_id
            and self.tax_category_id
            and self.policy_version.business_id != self.tax_category.business_id
        ):
            raise ValidationError({
                "tax_category": "Tax category and policy version must belong to the same Business."
            })

    def save(self, *args, **kwargs):
        self.full_clean()
        return super().save(*args, **kwargs)



class TaxPolicyAuditEvent(models.Model):
    """Append-only audit evidence for Tax Policy lifecycle operations."""

    class EventType(models.TextChoices):
        DRAFT_CREATED = "draft_created", "Draft created"
        DRAFT_UPDATED = "draft_updated", "Draft updated"
        DRAFT_VALIDATED = "draft_validated", "Draft validated"
        PUBLISHED = "published", "Published"
        SUPERSEDED = "superseded", "Superseded"
        RETIRED = "retired", "Retired"

    business = models.ForeignKey(
        Business, on_delete=models.PROTECT, related_name="tax_policy_audit_events"
    )
    policy_version = models.ForeignKey(
        TaxPolicyVersion, on_delete=models.PROTECT, related_name="audit_events"
    )
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT,
        related_name="tax_policy_audit_events",
    )
    event_type = models.CharField(max_length=24, choices=EventType.choices)
    revision = models.PositiveIntegerField()
    content_digest = models.CharField(max_length=64, blank=True, default="")
    details = models.JSONField(default=dict)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "tax_policy_audit_event"
        ordering = ("created_at", "pk")
        indexes = [
            models.Index(
                fields=("business", "created_at"),
                name="tax_policy_audit_scope_ix",
            ),
            models.Index(
                fields=("policy_version", "created_at"),
                name="tax_policy_audit_policy_ix",
            ),
        ]

    def save(self, *args, **kwargs):
        if self.pk:
            raise ValidationError("Tax Policy audit events are append-only.")
        if self.policy_version_id and self.business_id != self.policy_version.business_id:
            raise ValidationError("Audit event and policy must belong to the same Business.")
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError("Tax Policy audit events are retained and cannot be deleted.")



class TaxPolicyConfirmationChallenge(models.Model):
    """Short-lived, actor-bound, single-use authorization for publish/retire."""

    class Action(models.TextChoices):
        PUBLISH = "publish", "Publish"
        RETIRE = "retire", "Retire"

    business = models.ForeignKey(
        Business, on_delete=models.PROTECT, related_name="tax_policy_confirmation_challenges"
    )
    policy_version = models.ForeignKey(
        TaxPolicyVersion, on_delete=models.PROTECT, related_name="confirmation_challenges"
    )
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT,
        related_name="tax_policy_confirmation_challenges",
    )
    action = models.CharField(max_length=12, choices=Action.choices)
    expected_revision = models.PositiveIntegerField()
    expected_digest = models.CharField(max_length=64)
    challenge_digest = models.CharField(max_length=64, unique=True)
    idempotency_key_digest = models.CharField(max_length=64)
    requested_effective_to = models.DateTimeField(null=True, blank=True)
    expires_at = models.DateTimeField()
    consumed_at = models.DateTimeField(null=True, blank=True)
    result = models.JSONField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "tax_policy_confirmation_challenge"
        constraints = [
            models.UniqueConstraint(
                fields=("business", "actor", "action", "idempotency_key_digest"),
                name="tax_policy_challenge_idem_uq",
            ),
            models.CheckConstraint(
                condition=Q(expected_revision__gte=1),
                name="tax_policy_challenge_revision_ck",
            ),
            models.CheckConstraint(
                condition=Q(action="publish", requested_effective_to__isnull=True)
                | Q(action="retire", requested_effective_to__isnull=False),
                name="tax_policy_challenge_action_interval_ck",
            ),
            models.CheckConstraint(
                condition=Q(consumed_at__isnull=True, result__isnull=True)
                | Q(consumed_at__isnull=False, result__isnull=False),
                name="tax_policy_challenge_consumption_ck",
            ),
        ]
        indexes = [
            models.Index(
                fields=("business", "expires_at"),
                name="tax_policy_challenge_expiry_ix",
            ),
        ]

    def save(self, *args, **kwargs):
        if self.policy_version_id and self.business_id != self.policy_version.business_id:
            raise ValidationError("Challenge and policy must belong to the same Business.")
        return super().save(*args, **kwargs)
