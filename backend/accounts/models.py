import uuid

from django.contrib.auth.models import AbstractBaseUser, PermissionsMixin
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import Q

from accounts.currencies import CURRENCY_MINOR_UNITS, validate_currency_code
from accounts.enums import InvitationStatus
from accounts.managers import UserManager
from accounts.utils import generate_english_slug
from core.models import BaseModel


class User(AbstractBaseUser, PermissionsMixin, BaseModel):
    email = models.EmailField(
        unique=True
    )

    number = models.CharField(
        max_length=20,
        blank=True,
        unique=True
    )

    name = models.CharField(
        max_length=200
    )

    avatar = models.ImageField(
        upload_to="avatars/",
        blank=True,
        null=True
    )

    is_active = models.BooleanField(
        default=True
    )

    is_staff = models.BooleanField(
        default=False
    )

    USERNAME_FIELD = "email"

    objects = UserManager()

    def __str__(self):
        return self.email


class BusinessQuerySet(models.QuerySet):
    """Prevent ordinary ORM writes from bypassing Business lifecycle services."""

    def update(self, **kwargs):
        if "is_active" in kwargs:
            raise ValidationError(
                "Business.is_active must be changed through the lifecycle service."
            )
        if "currency_code" in kwargs:
            raise ValidationError(
                "Business.currency_code must be changed through the authorized profile application service."
            )
        return super().update(**kwargs)

    def bulk_update(self, objs, fields, batch_size=None):
        if "currency_code" in fields:
            raise ValidationError(
                "Business.currency_code must be changed through the authorized profile application service."
            )
        return super().bulk_update(objs, fields, batch_size=batch_size)


class Business(BaseModel):
    name = models.CharField(
        max_length=255
    )

    description = models.CharField(
        blank=True,
        null=True
    )

    slug = models.SlugField(
        unique=True
    )

    logo = models.ImageField(
        upload_to="businesses/logos/",
        blank=True,
        null=True
    )

    number = models.CharField(
        max_length=20,
        blank=True
    )

    address = models.TextField(
        blank=True
    )

    # Empty means the legacy business has not configured a checkout currency.
    # Quote/checkout code must reject an empty value rather than infer a default.
    currency_code = models.CharField(max_length=3, blank=True, default="")

    is_active = models.BooleanField(
        default=True
    )

    # Preserve inventory for existing businesses; onboarding opts out by default.
    inventory_enabled = models.BooleanField(default=True)

    objects = models.Manager.from_queryset(BusinessQuerySet)()

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=Q(currency_code__in=["", *CURRENCY_MINOR_UNITS.keys()]),
                name="business_currency_code_supported",
            ),
        ]

    def __str__(self):
        return self.name

    @staticmethod
    def generate_unique_slug(
            instance,
            base_value,
            field_name="slug"
    ):
        base_slug = generate_english_slug(base_value)

        while True:
            slug = f"{base_slug}-{uuid.uuid4().hex[:4]}"

            exists = (
                instance.__class__.objects
                .filter(**{field_name: slug})
                .exclude(pk=instance.pk)
                .exists()
            )

            if not exists:
                return slug

    def save(self, *args, **kwargs):
        if not self.slug:
            self.slug = self.generate_unique_slug(self, self.name)

        if self.currency_code:
            try:
                validate_currency_code(self.currency_code)
            except ValueError as exc:
                raise ValidationError({"currency_code": str(exc)}) from exc

        if self.pk and not self._state.adding:
            persisted_active = (
                type(self).objects.filter(pk=self.pk)
                .values_list("is_active", flat=True)
                .first()
            )
            if persisted_active is not None and persisted_active != self.is_active:
                raise ValidationError({
                    "is_active": "Business.is_active must be changed through the lifecycle service."
                })

        super().save(*args, **kwargs)


class Role(BaseModel):
    business = models.ForeignKey(
        Business,
        on_delete=models.CASCADE,
        related_name="roles",
        null=True,
        blank=True
    )

    name = models.CharField(
        max_length=100
    )

    code = models.CharField(
        max_length=50
    )

    is_system = models.BooleanField(
        default=False
    )

    class Meta:
        unique_together = (
            "business",
            "code"
        )


class Permission(BaseModel):
    name = models.CharField(
        max_length=100
    )

    code = models.CharField(
        max_length=100,
        unique=True
    )

    description = models.TextField(
        blank=True
    )

    def __str__(self):
        return self.name


class RolePermission(BaseModel):
    role = models.ForeignKey(
        Role,
        on_delete=models.CASCADE,
        related_name="role_permissions"
    )

    permission = models.ForeignKey(
        "Permission",
        on_delete=models.CASCADE
    )

    class Meta:
        unique_together = ("role", "permission")


class Membership(BaseModel):
    user = models.ForeignKey(
        "User",
        on_delete=models.CASCADE,
        related_name="memberships"
    )

    business = models.ForeignKey(
        "Business",
        on_delete=models.CASCADE,
        related_name="memberships"
    )

    role = models.ForeignKey(
        "Role",
        on_delete=models.PROTECT
    )

    is_active = models.BooleanField(
        default=True
    )

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["user", "business"],
                name="unique_user_business_membership",
            )
        ]




class Invitation(BaseModel):
    business = models.ForeignKey(
        Business,
        on_delete=models.CASCADE,
        related_name="invitations"
    )

    # The invitation targets an existing EatHub account. Email is retained as
    # a compatibility/display snapshot; authorization always uses invited_user.
    invited_user = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="received_invitations",
    )

    email = models.EmailField()

    role = models.ForeignKey(
        Role,
        on_delete=models.PROTECT,
        related_name="invitations"
    )

    invited_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        related_name="sent_invitations"
    )

    expires_at = models.DateTimeField(null=True, blank=True)
    accepted_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="accepted_invitations",
    )
    accepted_at = models.DateTimeField(null=True, blank=True)
    revoked_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="revoked_invitations",
    )
    revoked_at = models.DateTimeField(null=True, blank=True)
    revocation_reason = models.TextField(blank=True, default="")
    token = models.UUIDField(
        default=uuid.uuid4,
        unique=True,
        editable=False
    )

    status = models.CharField(
        max_length=20,
        choices=InvitationStatus.choices,
        default=InvitationStatus.PENDING
    )

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["business", "invited_user"],
                condition=Q(invited_user__isnull=False, status=InvitationStatus.PENDING),
                name="unique_pending_business_invited_user",
            ),
        ]

    def __str__(self):
        return self.email
