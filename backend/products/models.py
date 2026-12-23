from decimal import Decimal
import uuid

from django.conf import settings

from django.core.exceptions import ValidationError
from django.db import models

from core.models import BaseModel

from accounts.models import Business, User
from customer.models import Customer



class Menu(BaseModel):

    business = models.ForeignKey(Business, on_delete=models.CASCADE)

    name = models.CharField(max_length=120)
    category = models.CharField(max_length=120)

    description = models.TextField(null=True, blank=True)

    sort_order = models.IntegerField(default=0)

    is_active = models.BooleanField(default=True)

class MenuItem(BaseModel):

    business = models.ForeignKey(Business, on_delete=models.CASCADE)

    menu = models.ForeignKey(Menu, on_delete=models.CASCADE, related_name="items")

    name = models.CharField(max_length=120)
    description = models.TextField(null=True, blank=True)

    price = models.DecimalField(max_digits=10, decimal_places=2)

    image_url = models.CharField(
        max_length=500,
        null=True,
        blank=True
    )

    product = models.ForeignKey(
        "catalog.Product",
        on_delete=models.PROTECT,
        related_name="menu_items",
        null=True,
        blank=True,
    )

    recipe = models.OneToOneField(
        "inventory.Recipe",
        on_delete=models.PROTECT,
        related_name="menu_item",
        null=True,
        blank=True,
    )

    is_available = models.BooleanField(default=True)

    # Nullable for legacy compatibility; quote creation must reject unassigned items.
    tax_category = models.ForeignKey(
        "tax_policy.TaxCategory",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="menu_items",
    )


class Order(BaseModel):

    class Status(models.TextChoices):
        PENDING = "pending", "Pending"
        CONFIRMED = "confirmed", "Confirmed"
        PREPARING = "preparing", "Preparing"
        READY = "ready", "Ready"
        COMPLETED = "completed", "Completed"
        CANCELLED = "cancelled", "Cancelled"
        FAILED = "failed", "Failed"

    class OrderType(models.TextChoices):
        DINE_IN = "dine_in", "Dine In"
        TAKEAWAY = "takeaway", "Takeaway"
        DELIVERY = "delivery", "Delivery"

    class PaymentStatus(models.TextChoices):
        PENDING = "pending", "Pending"
        UNPAID = "unpaid"
        PAID = "paid", "Paid"
        FAILED = "failed", "Failed"
        REFUNDED = "refunded", "Refunded"

    class PaymentMethod(models.TextChoices):
        CASH = "cash"
        CARD = "card"
        CUSTOMER_ACCOUNT = "customer_account"

    business = models.ForeignKey(Business, on_delete=models.CASCADE)
    # Immutable ISO 4217 snapshot; NULL means the business had no configured currency.
    currency_code = models.CharField(max_length=3, null=True, blank=True, editable=False)
    # Null means legacy order; otherwise this freezes inventory mode at confirmation.
    inventory_tracking_enabled = models.BooleanField(null=True, blank=True, default=None)

    customer = models.ForeignKey(
        Customer,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="orders",
    )
    table = models.IntegerField(null=True, blank=True)

    order_type = models.CharField(
        max_length=20,
        choices=OrderType.choices,
    )

    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.PENDING,
    )

    payment_method = models.CharField(
        max_length=30,
        choices=PaymentMethod.choices,
        default=PaymentMethod.CASH,
    )
    subtotal = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    discount = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    tax = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    total_amount = models.DecimalField(max_digits=12, decimal_places=2, default=0)

    payment_status = models.CharField(
        max_length=20,
        choices=PaymentStatus.choices,
        default=PaymentStatus.PENDING,
    )

    notes = models.TextField(null=True, blank=True)
    idempotency_key = models.UUIDField(null=True, blank=True)
    payload_fingerprint = models.CharField(max_length=64, null=True, blank=True)

    def save(self, *args, **kwargs):
        if self.pk and not self._state.adding:
            previous = type(self).objects.only("currency_code").get(pk=self.pk)
            if previous.currency_code != self.currency_code:
                raise ValidationError("An order currency snapshot is immutable.")
        return super().save(*args, **kwargs)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=("business", "idempotency_key"),
                condition=models.Q(idempotency_key__isnull=False),
                name="order_business_idem_key_uq",
            ),
        ]


class OrderStatusHistory(models.Model):
    """Append-only record of an order status transition."""

    business = models.ForeignKey(
        "accounts.Business",
        on_delete=models.PROTECT,
        related_name="order_status_history",
    )
    order_id_snapshot = models.PositiveBigIntegerField()
    from_status = models.CharField(
        max_length=20,
        choices=Order.Status.choices,
        null=True,
        blank=True,
    )
    to_status = models.CharField(
        max_length=20,
        choices=Order.Status.choices,
    )
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="order_status_changes",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "order_status_history"
        indexes = [
            models.Index(
                fields=("business", "order_id_snapshot", "created_at"),
                name="order_status_hist_scope_ix",
            ),
        ]
        ordering = ("created_at", "pk")

    def save(self, *args, **kwargs):
        if self.pk:
            raise ValidationError("Order status history entries are immutable.")
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError("Order status history entries are retained for audit.")


class OrderPaymentEvent(models.Model):
    """Append-only audit snapshot for financially relevant order mutations."""
    class EventType(models.TextChoices):
        PAYMENT_UPDATED = "payment_updated", "Payment updated"
        PAYMENT_SETTLED = "payment_settled", "Payment settled"
        PAYMENT_REFUNDED = "payment_refunded", "Payment refunded"
        ORDER_TOTAL_CHANGED = "order_total_changed", "Order total changed"

    business = models.ForeignKey("accounts.Business", on_delete=models.PROTECT, related_name="order_payment_events")
    order_id_snapshot = models.PositiveBigIntegerField()
    event_type = models.CharField(max_length=32, choices=EventType.choices)
    from_payment_status = models.CharField(max_length=20, null=True, blank=True)
    to_payment_status = models.CharField(max_length=20, null=True, blank=True)
    from_payment_method = models.CharField(max_length=30, null=True, blank=True)
    to_payment_method = models.CharField(max_length=30, null=True, blank=True)
    from_total_amount = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True)
    to_total_amount = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True)
    metadata = models.JSONField(default=dict, blank=True)
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="order_payment_events")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "order_payment_event"
        ordering = ("created_at", "pk")
        indexes = [models.Index(fields=("business", "order_id_snapshot", "created_at"), name="order_payment_evt_scope_ix")]

    def save(self, *args, **kwargs):
        if self.pk:
            raise ValidationError("Order payment events are immutable.")
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError("Order payment events are retained for audit.")


class OrderItem(BaseModel):
    order = models.ForeignKey(
        Order,
        related_name="items",
        on_delete=models.CASCADE,
    )

    menu_item = models.ForeignKey(
        MenuItem,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
    )

    menu_item_name = models.CharField(max_length=120)

    # Immutable Catalog identity captured at order creation; intentionally no cross-module FK.
    catalog_product_id = models.PositiveBigIntegerField(null=True, blank=True)
    catalog_product_name = models.CharField(max_length=120, null=True, blank=True)

    quantity = models.PositiveIntegerField()

    unit_price = models.DecimalField(
        max_digits=12,
        decimal_places=2,
    )

    total_price = models.DecimalField(
        max_digits=12,
        decimal_places=2,
    )

    notes = models.TextField(
        null=True,
        blank=True,
    )




INVENTORY_UNITS = (("kg", "kg"), ("g", "g"), ("l", "l"), ("ml", "ml"), ("pc", "pc"), ("pk", "pk"))


class OrderItemRecipeSnapshot(models.Model):
    """Immutable recipe/yield basis captured when an order is confirmed."""

    business = models.ForeignKey(Business, on_delete=models.PROTECT, related_name="order_recipe_snapshots")
    order = models.ForeignKey(Order, on_delete=models.PROTECT, related_name="recipe_snapshots")
    order_item = models.OneToOneField(
        OrderItem, on_delete=models.PROTECT, related_name="inventory_recipe_snapshot"
    )
    recipe = models.ForeignKey("inventory.Recipe", on_delete=models.PROTECT, related_name="order_snapshots")
    recipe_output_ingredient = models.ForeignKey(
        "inventory.Ingredient", on_delete=models.PROTECT, related_name="order_output_snapshots"
    )
    recipe_updated_at = models.DateTimeField()
    output_quantity = models.DecimalField(max_digits=36, decimal_places=12)
    output_unit = models.CharField(max_length=2, choices=INVENTORY_UNITS)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "order_item_recipe_snapshot"
        indexes = [models.Index(fields=("business", "order"), name="order_snapshot_scope_ix")]
        constraints = [
            models.CheckConstraint(condition=models.Q(output_quantity__gt=0), name="order_recipe_snapshot_yield_ck"),
            models.CheckConstraint(condition=models.Q(output_unit="pc"), name="order_recipe_snapshot_unit_ck"),
        ]

    def save(self, *args, **kwargs):
        if self.pk:
            raise ValidationError("Confirmed order recipe snapshots are immutable.")
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError("Confirmed order recipe snapshots are retained for audit.")


class OrderItemIngredientRequirement(models.Model):
    """Immutable canonical-unit requirement derived from a recipe snapshot."""

    snapshot = models.ForeignKey(
        OrderItemRecipeSnapshot, on_delete=models.PROTECT, related_name="requirements"
    )
    ingredient = models.ForeignKey(
        "inventory.Ingredient", on_delete=models.PROTECT, related_name="order_requirements"
    )
    recipe_input_id = models.PositiveBigIntegerField()
    standard_quantity = models.DecimalField(max_digits=36, decimal_places=12)
    unit = models.CharField(max_length=2, choices=INVENTORY_UNITS)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "order_item_ingredient_requirement"
        constraints = [
            models.UniqueConstraint(fields=("snapshot", "ingredient"), name="order_req_snapshot_item_uq"),
            models.CheckConstraint(condition=models.Q(standard_quantity__gt=0), name="order_req_qty_positive_ck"),
            models.CheckConstraint(condition=models.Q(unit__in=("kg", "g", "l", "ml", "pc", "pk")), name="order_req_unit_ck"),
            models.CheckConstraint(condition=models.Q(recipe_input_id__gt=0), name="order_req_input_id_ck"),
        ]

    def save(self, *args, **kwargs):
        if self.pk:
            raise ValidationError("Confirmed order ingredient requirements are immutable.")
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError("Confirmed order ingredient requirements are retained for audit.")


class OrderInventoryConsumption(BaseModel):
    """Idempotent actual-consumption posting for one order."""

    business = models.ForeignKey(Business, on_delete=models.PROTECT, related_name="inventory_consumptions")
    order = models.ForeignKey(Order, on_delete=models.PROTECT, related_name="inventory_consumptions")
    idempotency_key = models.UUIDField()
    payload_fingerprint = models.CharField(max_length=64)
    actor = models.ForeignKey(User, on_delete=models.PROTECT, related_name="inventory_consumptions")
    inventory_operation = models.ForeignKey(
        "inventory.InventoryOperation", null=True, blank=True, on_delete=models.PROTECT,
        related_name="order_consumptions",
    )

    class Meta:
        db_table = "order_inventory_consumption"
        constraints = [
            models.UniqueConstraint(fields=("business", "idempotency_key"), name="order_consumption_idem_uq"),
        ]

    def save(self, *args, **kwargs):
        if self.pk:
            previous = type(self).objects.get(pk=self.pk)
            immutable = (
                "business_id", "order_id", "idempotency_key", "payload_fingerprint", "actor_id"
            )
            if any(getattr(previous, field) != getattr(self, field) for field in immutable):
                raise ValidationError("Posted order consumption headers are immutable.")
            if previous.inventory_operation_id and previous.inventory_operation_id != self.inventory_operation_id:
                raise ValidationError("A consumption operation link cannot be changed.")
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError("Posted order consumption history is retained for audit.")


class OrderInventoryConsumptionLine(models.Model):
    consumption = models.ForeignKey(
        OrderInventoryConsumption, on_delete=models.PROTECT, related_name="lines"
    )
    requirement = models.ForeignKey(
        OrderItemIngredientRequirement, on_delete=models.PROTECT, related_name="consumption_lines"
    )
    actual_quantity = models.DecimalField(max_digits=36, decimal_places=12)
    unit = models.CharField(max_length=2, choices=INVENTORY_UNITS)
    inventory_movement = models.ForeignKey(
        "inventory.InventoryV1StockMovement", null=True, blank=True, on_delete=models.PROTECT,
        related_name="order_consumption_lines",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "order_inventory_consumption_line"
        constraints = [
            models.UniqueConstraint(fields=("consumption", "requirement"), name="order_consumption_req_uq"),
            models.CheckConstraint(condition=models.Q(actual_quantity__gte=0), name="order_consumption_qty_nonneg_ck"),
            models.CheckConstraint(condition=models.Q(unit__in=("kg", "g", "l", "ml", "pc", "pk")), name="order_consumption_unit_ck"),
        ]

    def save(self, *args, **kwargs):
        if self.pk:
            previous = type(self).objects.get(pk=self.pk)
            immutable = ("consumption_id", "requirement_id", "actual_quantity", "unit")
            if any(getattr(previous, field) != getattr(self, field) for field in immutable):
                raise ValidationError("Posted order consumption lines are immutable.")
            if previous.inventory_movement_id and previous.inventory_movement_id != self.inventory_movement_id:
                raise ValidationError("A consumption line's movement link cannot be changed.")
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError("Posted order consumption history is retained for audit.")




class CartDraft(BaseModel):
    """Single mutable cart draft owned by one independent TableSession."""
    class State(models.TextChoices):
        DRAFT = "draft", "Draft"

    public_id = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    business = models.ForeignKey(Business, on_delete=models.PROTECT, related_name="cart_drafts")
    table_session = models.OneToOneField("table_context.TableSession", on_delete=models.PROTECT, related_name="cart_draft")
    revision = models.PositiveIntegerField(default=1)
    state = models.CharField(max_length=16, choices=State.choices, default=State.DRAFT)
    expires_at = models.DateTimeField()

    class Meta:
        db_table = "products_cart_draft"
        indexes = [models.Index(fields=("business", "state", "expires_at"), name="cart_draft_bus_state_ix")]
        constraints = [models.CheckConstraint(condition=models.Q(revision__gte=1), name="cart_draft_revision_ck")]


class CartDraftItem(BaseModel):
    """Current selected item and quantity; mutable drafts never persist client prices."""
    draft = models.ForeignKey(CartDraft, on_delete=models.CASCADE, related_name="items")
    menu_item = models.ForeignKey(MenuItem, on_delete=models.PROTECT, related_name="cart_draft_items")
    quantity = models.PositiveSmallIntegerField()

    class Meta:
        db_table = "products_cart_draft_item"
        constraints = [
            models.UniqueConstraint(fields=("draft", "menu_item"), name="cart_item_draft_menu_uq"),
            models.CheckConstraint(condition=models.Q(quantity__gte=1, quantity__lte=99), name="cart_item_qty_range_ck"),
        ]
        indexes = [models.Index(fields=("draft", "menu_item"), name="cart_item_draft_menu_ix")]


# Compatibility re-exports; financial models are owned by the Financial module.
from financial.models import CustomerAccount, CustomerTransaction, OrderRefund
