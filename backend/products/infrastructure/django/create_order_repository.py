"""Django persistence adapter for tenant-scoped, idempotent order creation."""

from decimal import Decimal
import hashlib
import json

from django.db import IntegrityError, transaction
from rest_framework.exceptions import ValidationError

from accounts.currencies import currency_minor_units
from accounts.models import Business
from core.models import ActivityLog
from products.application.create_order_data import CreateOrderData
from products.models import Customer, MenuItem, Order, OrderItem, OrderStatusHistory


class DjangoCreateOrderRepository:
    """Own order creation transactions, row locks, and ORM persistence."""

    @staticmethod
    def _fingerprint(data: CreateOrderData) -> str:
        payload = {
            "customer_id": data.customer_id,
            "table": data.table,
            "order_type": data.order_type,
            "notes": data.notes,
            "items": [
                {"menu_item_id": item.menu_item_id, "quantity": item.quantity, "notes": item.notes}
                for item in data.items
            ],
        }
        canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()

    def create_order(self, *, business_id: int, actor_id: int | None, data: CreateOrderData) -> int:
        fingerprint = self._fingerprint(data)
        if data.idempotency_key is not None:
            existing = Order.objects.filter(
                business_id=business_id, idempotency_key=data.idempotency_key
            ).first()
            if existing is not None:
                if existing.payload_fingerprint != fingerprint:
                    raise ValidationError({
                        "idempotency_key": "This key was already used with a different order payload."
                    })
                return existing.pk
        try:
            return self._create_transaction(
                business_id=business_id, actor_id=actor_id, data=data, fingerprint=fingerprint
            )
        except IntegrityError:
            if data.idempotency_key is None:
                raise
            existing = Order.objects.filter(
                business_id=business_id, idempotency_key=data.idempotency_key
            ).first()
            if existing is None:
                raise
            if existing.payload_fingerprint != fingerprint:
                raise ValidationError({
                    "idempotency_key": "This key was already used with a different order payload."
                })
            return existing.pk

    @staticmethod
    @transaction.atomic
    def _create_transaction(*, business_id: int, actor_id: int | None,
                            data: CreateOrderData, fingerprint: str) -> int:
        business = Business.objects.select_for_update(of=("self",)).filter(pk=business_id).first()
        if business is None:
            raise ValidationError("Business does not exist.")
        currency_code = business.currency_code or None
        if currency_code is not None and currency_minor_units(currency_code) != 2:
            raise ValidationError("Orders currently support only currencies with two minor units.")

        customer = None
        if data.customer_id is not None:
            customer = Customer.objects.filter(
                pk=data.customer_id, business_id=business_id
            ).first()
            if customer is None:
                raise ValidationError("Customer does not belong to this business.")

        menu_item_ids = [item.menu_item_id for item in data.items]
        menu_items = (
            MenuItem.objects.select_for_update(of=("self",))
            .filter(id__in=menu_item_ids, business_id=business_id)
            .select_related("menu", "product")
            .in_bulk()
        )
        for item in data.items:
            menu_item = menu_items.get(item.menu_item_id)
            if menu_item is None:
                raise ValidationError({"items": "Invalid menu item for this business."})
            if menu_item.business_id != menu_item.menu.business_id:
                raise ValidationError({"items": "Menu item and parent menu business do not match."})
            if menu_item.menu.business_id != business_id:
                raise ValidationError({"items": "Menu item does not belong to an active menu for this business."})
            if not menu_item.menu.is_active:
                raise ValidationError({"items": "One or more selected menu items belong to an inactive menu."})
            if not menu_item.is_available:
                raise ValidationError({"items": "One or more selected menu items are unavailable."})

        order = Order.objects.create(
            business_id=business_id, currency_code=currency_code, customer=customer, table=data.table,
            order_type=data.order_type, notes=data.notes, status=Order.Status.PENDING,
            subtotal=Decimal("0"), discount=data.discount or Decimal("0"),
            tax=data.tax or Decimal("0"), total_amount=Decimal("0"),
            idempotency_key=data.idempotency_key,
            payload_fingerprint=fingerprint if data.idempotency_key is not None else None,
        )
        OrderStatusHistory.objects.create(
            business_id=business_id, order_id_snapshot=order.pk,
            from_status=None, to_status=order.status, actor_id=actor_id,
        )
        subtotal = Decimal("0")
        for item in data.items:
            menu_item = menu_items[item.menu_item_id]
            total_price = menu_item.price * item.quantity
            OrderItem.objects.create(
                order=order, menu_item=menu_item, menu_item_name=menu_item.name,
                catalog_product_id=menu_item.product_id,
                catalog_product_name=menu_item.product.name if menu_item.product_id else None,
                quantity=item.quantity, unit_price=menu_item.price,
                total_price=total_price, notes=item.notes,
            )
            subtotal += total_price
        order.subtotal = subtotal
        order.total_amount = subtotal - (order.discount or Decimal("0")) + (order.tax or Decimal("0"))
        order.save(update_fields=["subtotal", "total_amount"])
        ActivityLog.objects.create(
            business_id=business_id, user_id=actor_id,
            action=ActivityLog.Action.ORDER_CREATED, title="سفارش جدید ثبت شد",
            description=f"سفارش شماره {order.id} ثبت شد.",
            entity_type="order", entity_id=order.id,
        )
        return order.pk
