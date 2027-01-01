from django.conf import settings
from rest_framework.exceptions import ValidationError
from django.db import models

from core.models import BaseModel


class CustomerAccount(BaseModel):
    business = models.ForeignKey("accounts.Business", on_delete=models.CASCADE)
    customer = models.OneToOneField(
        "customer.Customer",
        on_delete=models.CASCADE,
        related_name="account",
    )
    balance = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    ledger_opening_balance = models.DecimalField(
        max_digits=12, decimal_places=2, default=0
    )
    ledger_opening_balance_verified = models.BooleanField(default=False)

    class Meta:
        db_table = "products_customeraccount"


class OrderRefund(BaseModel):
    """Auditable record of a completed full refund for an order."""

    order = models.ForeignKey(
        "products.Order", on_delete=models.PROTECT, related_name="refunds"
    )
    business = models.ForeignKey(
        "accounts.Business", on_delete=models.PROTECT, related_name="order_refunds"
    )
    customer = models.ForeignKey(
        "customer.Customer",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="order_refunds",
    )
    payment_method = models.CharField(
        max_length=30,
        choices=[
            ("cash", "Cash"),
            ("card", "Card"),
            ("customer_account", "Customer Account"),
        ],
    )
    amount = models.DecimalField(max_digits=12, decimal_places=2)
    # Currency and minor-unit amount are snapshots of the refunded settlement.
    # Null is retained only for historical refunds created before currency authority.
    currency = models.CharField(max_length=3, null=True, blank=True)
    amount_minor = models.PositiveBigIntegerField(null=True, blank=True)
    original_payment_event = models.ForeignKey(
        "products.OrderPaymentEvent",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="refunds",
    )
    external_refund_confirmed = models.BooleanField(default=False)
    reason = models.TextField()
    reference = models.CharField(max_length=200, blank=True)
    idempotency_key = models.UUIDField(unique=True)
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="order_refunds",
    )

    class Meta:
        db_table = "products_orderrefund"
        constraints = [
            models.CheckConstraint(
                condition=models.Q(amount__gt=0),
                name="order_refund_positive_amt",
            ),
            models.CheckConstraint(
                condition=(
                    models.Q(currency__isnull=True, amount_minor__isnull=True)
                    | models.Q(currency__isnull=False, amount_minor__gt=0)
                ),
                name="order_refund_currency_amount_ck",
            ),
            models.CheckConstraint(
                condition=(
                    models.Q(external_refund_confirmed=False)
                    | models.Q(original_payment_event__isnull=False)
                ),
                name="order_refund_external_evidence_ck",
            ),
            models.UniqueConstraint(
                fields=("original_payment_event",),
                condition=models.Q(original_payment_event__isnull=False),
                name="order_refund_original_payment_uq",
            ),
        ]

    def save(self, *args, **kwargs):
        if self.pk:
            raise ValidationError("Completed order refunds are immutable.")
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError("Completed order refunds are retained for audit.")


class CustomerTransaction(BaseModel):
    class Type(models.TextChoices):
        CREDIT = "credit", "Credit"
        DEBIT = "debit", "Debit"
        ADJUST = "adjust", "Adjust"

    account = models.ForeignKey(
        CustomerAccount,
        on_delete=models.CASCADE,
        related_name="transactions",
    )
    order = models.ForeignKey(
        "products.Order", null=True, blank=True, on_delete=models.SET_NULL
    )
    type = models.CharField(max_length=10, choices=Type.choices)
    amount = models.DecimalField(max_digits=12, decimal_places=2)
    balance_after = models.DecimalField(
        max_digits=12, decimal_places=2, default=0
    )
    is_order_settlement = models.BooleanField(default=False)
    is_order_settlement_verified = models.BooleanField(default=False)
    refund = models.ForeignKey(
        OrderRefund,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="transactions",
    )
    description = models.TextField(null=True, blank=True)

    class Meta:
        db_table = "products_customertransaction"
        constraints = [
            models.UniqueConstraint(
                fields=("refund",),
                condition=models.Q(refund__isnull=False),
                name="uniq_txn_refund",
            ),
        ]
