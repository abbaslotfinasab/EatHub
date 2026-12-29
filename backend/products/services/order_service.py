from django.shortcuts import get_object_or_404
from rest_framework.exceptions import ValidationError
from products.models import CustomerTransaction, OrderRefund, OrderPaymentEvent
from accounts.models import Business

from products.models import CustomerAccount, OrderItem, Order, MenuItem, OrderStatusHistory
from django.db import IntegrityError, transaction
from decimal import Decimal
import hashlib
import json

from products.services.wallet_service import WalletService
from products.services.order_inventory_service import OrderInventoryService
from core.models import ActivityLog
from core.services.ActivityLogService import ActivityLogService


class OrderService:

    @staticmethod
    def _record_payment_event(*, business, order, user, event_type, before_status,
                              after_status, before_method, after_method, before_total,
                              after_total, metadata=None):
        if before_status == after_status and before_method == after_method and before_total == after_total:
            return None
        return OrderPaymentEvent.objects.create(
            business=business, order_id_snapshot=order.pk, event_type=event_type,
            from_payment_status=before_status, to_payment_status=after_status,
            from_payment_method=before_method, to_payment_method=after_method,
            from_total_amount=before_total, to_total_amount=after_total,
            metadata=metadata or {}, actor=user,
        )

    @staticmethod
    def create_order(*, business, validated_data, user=None, idempotency_key=None):
        fingerprint = OrderService._order_creation_fingerprint(validated_data)

        if idempotency_key is not None:
            existing = Order.objects.filter(
                business=business, idempotency_key=idempotency_key
            ).first()
            if existing is not None:
                if existing.payload_fingerprint != fingerprint:
                    raise ValidationError({
                        "idempotency_key": "This key was already used with a different order payload."
                    })
                return existing

        try:
            return OrderService._create_order_transaction(
                business=business,
                validated_data=validated_data,
                user=user,
                idempotency_key=idempotency_key,
                payload_fingerprint=fingerprint,
            )
        except IntegrityError:
            if idempotency_key is None:
                raise
            existing = Order.objects.filter(
                business=business, idempotency_key=idempotency_key
            ).first()
            if existing is None:
                raise
            if existing.payload_fingerprint != fingerprint:
                raise ValidationError({
                    "idempotency_key": "This key was already used with a different order payload."
                })
            return existing

    @staticmethod
    def _order_creation_fingerprint(validated_data):
        customer = validated_data.get("customer")
        payload = {
            "customer_id": customer.pk if customer is not None else None,
            "table": validated_data.get("table"),
            "order_type": validated_data["order_type"],
            "notes": validated_data.get("notes"),
            "items": [
                {
                    "menu_item_id": item["menu_item_id"],
                    "quantity": item["quantity"],
                    "notes": item.get("notes"),
                }
                for item in validated_data["items"]
            ],
        }
        canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()

    @staticmethod
    @transaction.atomic
    def _create_order_transaction(
        *, business, validated_data, user, idempotency_key, payload_fingerprint
    ):
        business = Business.objects.select_for_update(of=("self",)).get(pk=business.pk)
        if not business.default_currency:
            raise ValidationError({"currency": "Set the business default currency before creating orders."})
        items_data = list(validated_data["items"])
        customer = validated_data.get("customer")
        if customer and customer.business_id != business.id:
            raise ValidationError("Customer does not belong to this business.")

        # Lock the selected items and their parent menus while validating availability.
        # Validate the complete cart before creating any order records.
        menu_item_ids = [item["menu_item_id"] for item in items_data]
        menu_items = (
            MenuItem.objects.select_for_update(of=("self",))
            .filter(id__in=menu_item_ids, business=business)
            .select_related("menu", "product")
            .in_bulk()
        )

        for item in items_data:
            menu_item = menu_items.get(item["menu_item_id"])
            if menu_item is None:
                raise ValidationError({"items": "Invalid menu item for this business."})
            if menu_item.business_id != menu_item.menu.business_id:
                raise ValidationError({"items": "Menu item and parent menu business do not match."})
            if menu_item.menu.business_id != business.id:
                raise ValidationError({"items": "Menu item does not belong to an active menu for this business."})
            if not menu_item.menu.is_active:
                raise ValidationError({"items": "One or more selected menu items belong to an inactive menu."})
            if not menu_item.is_available:
                raise ValidationError({"items": "One or more selected menu items are unavailable."})

        order = Order.objects.create(
            business=business,
            currency=business.default_currency,
            customer=customer,
            table=validated_data.get("table"),
            order_type=validated_data["order_type"],
            notes=validated_data.get("notes"),
            status=Order.Status.PENDING,
            subtotal=Decimal("0"),
            discount=validated_data.get("discount") or Decimal("0"),
            tax=validated_data.get("tax") or Decimal("0"),
            total_amount=Decimal("0"),
            idempotency_key=idempotency_key,
            payload_fingerprint=payload_fingerprint if idempotency_key is not None else None,
        )

        OrderStatusHistory.objects.create(
            business=business,
            order_id_snapshot=order.pk,
            from_status=None,
            to_status=order.status,
            actor=user,
        )

        subtotal = Decimal("0")

        for item in items_data:
            menu_item = menu_items[item["menu_item_id"]]
            quantity = item["quantity"]
            unit_price = menu_item.price
            total_price = unit_price * quantity

            OrderItem.objects.create(
                order=order,
                menu_item=menu_item,
                menu_item_name=menu_item.name,
                catalog_product_id=menu_item.product_id,
                catalog_product_name=menu_item.product.name if menu_item.product_id else None,
                quantity=quantity,
                unit_price=unit_price,
                total_price=total_price,
                notes=item.get("notes"),
            )

            subtotal += total_price

        discount = order.discount or Decimal("0")
        tax = order.tax or Decimal("0")

        order.subtotal = subtotal
        total = OrderService.calculate_total(
            subtotal=subtotal,
            discount=discount,
            tax=tax,
        )

        order.total_amount = total

        order.save(
            update_fields=[
                "subtotal",
                "total_amount",
            ]
        )

        ActivityLogService.record(
            business=business,
            user=user,
            action=ActivityLog.Action.ORDER_CREATED,
            title="سفارش جدید ثبت شد",
            description=f"سفارش شماره {order.id} ثبت شد.",
            entity_type="order",
            entity_id=order.id,
        )

        return order

    @staticmethod
    @transaction.atomic
    def update_order(*, business, order_id, validated_data, user=None):

        order = get_object_or_404(
            Order.objects.select_for_update(),
            id=order_id,
            business=business,
        )
        previous_payment_status = order.payment_status
        previous_payment_method = order.payment_method
        previous_total_amount = order.total_amount

        has_order_transactions = CustomerTransaction.objects.filter(order=order).exists()
        wallet_settled = (
            order.payment_method == Order.PaymentMethod.CUSTOMER_ACCOUNT
            and (order.payment_status == Order.PaymentStatus.PAID or has_order_transactions)
        )
        if has_order_transactions and "customer" in validated_data and validated_data["customer"] != order.customer:
            raise ValidationError("The customer cannot be changed after wallet settlement.")
        financial_edit = bool(
            {"customer", "items", "discount", "tax"}.intersection(validated_data)
        )
        if (
            order.status == Order.Status.CANCELLED
            and order.payment_method == Order.PaymentMethod.CUSTOMER_ACCOUNT
            and order.payment_status == Order.PaymentStatus.PAID
            and financial_edit
        ):
            raise ValidationError(
                "Reopen a settled customer-account order before changing its total."
            )
        if (
            order.payment_status == Order.PaymentStatus.PAID
            and financial_edit
            and order.payment_method != Order.PaymentMethod.CUSTOMER_ACCOUNT
        ):
            raise ValidationError("Paid orders cannot be financially modified.")

        if "items" in validated_data and order.status != Order.Status.PENDING:
            raise ValidationError("Order items cannot be changed after inventory requirements are confirmed.")

        items_data = validated_data.pop("items", None)

        customer = validated_data.get("customer", order.customer)
        if customer and customer.business_id != business.id:
            raise ValidationError("Customer does not belong to this business.")

        order.customer = customer
        for field in ("table", "order_type", "notes"):
            if field in validated_data:
                setattr(order, field, validated_data[field])

        order.discount = validated_data.get(
            "discount",
            order.discount,
        ) or Decimal("0")

        order.tax = validated_data.get(
            "tax",
            order.tax,
        ) or Decimal("0")

        if "discount" in validated_data or "tax" in validated_data:
            order.total_amount = OrderService.calculate_total(
                subtotal=order.subtotal,
                discount=order.discount,
                tax=order.tax,
            )

        if items_data is None:
            order.save()
            if financial_edit and (wallet_settled or has_order_transactions):
                OrderService._reconcile_order_settlement(
                    order=order,
                    business=business,
                    target_amount=OrderService._wallet_target(order),
                    previous_payment_status=order.payment_status,
                )
            OrderService._record_payment_event(
                business=business, order=order, user=user,
                event_type=(OrderPaymentEvent.EventType.ORDER_TOTAL_CHANGED
                            if previous_total_amount != order.total_amount
                            else OrderPaymentEvent.EventType.PAYMENT_UPDATED),
                before_status=previous_payment_status, after_status=order.payment_status,
                before_method=previous_payment_method, after_method=order.payment_method,
                before_total=previous_total_amount, after_total=order.total_amount,
            )
            ActivityLogService.record(
                business=business,
                user=user,
                action=ActivityLog.Action.UPDATE,
                title="سفارش ویرایش شد",
                description=f"سفارش شماره {order.id} ویرایش شد.",
                entity_type="order",
                entity_id=order.id,
            )
            return order

        # حذف آیتم‌های قبلی
        order.items.all().delete()

        subtotal = Decimal("0")

        menu_item_ids = [
            item["menu_item_id"]
            for item in items_data
        ]

        menu_items = MenuItem.objects.filter(
            business=business,
            id__in=menu_item_ids,
        ).select_related("product").in_bulk()

        for item in items_data:

            menu_item = menu_items.get(
                item["menu_item_id"]
            )

            if not menu_item:
                raise ValidationError({"items": "Invalid menu item for this business."})

            quantity = item["quantity"]

            unit_price = menu_item.price

            total_price = quantity * unit_price

            OrderItem.objects.create(
                order=order,
                menu_item=menu_item,
                menu_item_name=menu_item.name,
                catalog_product_id=menu_item.product_id,
                catalog_product_name=menu_item.product.name if menu_item.product_id else None,
                quantity=quantity,
                unit_price=unit_price,
                total_price=total_price,
                notes=item.get("notes"),
            )

            subtotal += total_price

        order.subtotal = subtotal

        order.total_amount = OrderService.calculate_total(
            subtotal=subtotal,
            discount=order.discount,
            tax=order.tax,
        )
        order.save()
        if financial_edit and (wallet_settled or has_order_transactions):
            OrderService._reconcile_order_settlement(
                order=order,
                business=business,
                target_amount=OrderService._wallet_target(order),
                previous_payment_status=order.payment_status,
            )
        OrderService._record_payment_event(
            business=business, order=order, user=user,
            event_type=(OrderPaymentEvent.EventType.ORDER_TOTAL_CHANGED
                        if previous_total_amount != order.total_amount
                        else OrderPaymentEvent.EventType.PAYMENT_UPDATED),
            before_status=previous_payment_status, after_status=order.payment_status,
            before_method=previous_payment_method, after_method=order.payment_method,
            before_total=previous_total_amount, after_total=order.total_amount,
        )
        ActivityLogService.record(
            business=business,
            user=user,
            action=ActivityLog.Action.UPDATE,
            title="سفارش ویرایش شد",
            description=f"سفارش شماره {order.id} ویرایش شد.",
            entity_type="order",
            entity_id=order.id,
        )
        return order

    @staticmethod
    @transaction.atomic
    def delete_order(order, user=None):
        order = Order.objects.select_for_update().get(pk=order.pk)
        from products.models import OrderItemRecipeSnapshot

        if order.status not in (Order.Status.PENDING, Order.Status.CANCELLED, Order.Status.FAILED) or OrderItemRecipeSnapshot.objects.filter(order_id=order.pk).exists():
            raise ValidationError("Orders with inventory history must be cancelled, not deleted.")
        has_transactions = CustomerTransaction.objects.filter(order=order).exists()
        safely_deletable_payment_statuses = (
            Order.PaymentStatus.PENDING,
            Order.PaymentStatus.UNPAID,
            Order.PaymentStatus.FAILED,
        )
        if order.payment_status not in safely_deletable_payment_statuses or has_transactions:
            raise ValidationError(
                "Only unsettled orders without wallet transactions can be deleted."
            )
        ActivityLogService.record(
            business=order.business,
            user=user,
            action=ActivityLog.Action.DELETE,
            title="سفارش حذف شد",
            description=f"سفارش شماره {order.id} حذف شد.",
            entity_type="order",
            entity_id=order.id,
        )
        order.delete()

    @staticmethod
    def calculate_total(subtotal: Decimal, discount: Decimal, tax: Decimal) -> Decimal:
        return subtotal - discount + tax

    @staticmethod
    @transaction.atomic
    def update_status(
            *,
            business,
            order_id,
            status=None,
            payment_status=None,
            payment_method=None,
            user=None,
    ):

        order = get_object_or_404(Order.objects.select_for_update(), id=order_id, business=business)
        previous_status = order.status
        previous_payment_status = order.payment_status
        previous_payment_method = order.payment_method
        for value, choices, field in (
            (status, Order.Status.values, "status"),
            (payment_status, Order.PaymentStatus.values, "payment_status"),
            (payment_method, Order.PaymentMethod.values, "payment_method"),
        ):
            if value is not None and value not in choices:
                raise ValidationError({field: "Unsupported value."})

        new_method = payment_method if payment_method is not None else previous_payment_method
        new_status = status if status is not None else previous_status
        new_payment_status = (
            payment_status if payment_status is not None else previous_payment_status
        )
        # CASH/CARD settlement must go through the dedicated receipt workflow.
        # The generic status endpoint has no receipt evidence or payment idempotency.
        # CUSTOMER_ACCOUNT remains supported here because this path reconciles the
        # authoritative wallet ledger in the same transaction.
        if (
            payment_status == Order.PaymentStatus.PAID
            and new_method != Order.PaymentMethod.CUSTOMER_ACCOUNT
        ):
            raise ValidationError({
                "payment_status": (
                    "Cash/card payments must be recorded through the dedicated "
                    "payment receipt operation."
                )
            })
        allowed_status_transitions = {
            Order.Status.PENDING: {
                Order.Status.PENDING, Order.Status.CONFIRMED,
                Order.Status.CANCELLED, Order.Status.FAILED,
            },
            Order.Status.CONFIRMED: {
                Order.Status.CONFIRMED, Order.Status.PREPARING,
                Order.Status.CANCELLED, Order.Status.FAILED,
            },
            Order.Status.PREPARING: {
                Order.Status.PREPARING, Order.Status.READY,
                Order.Status.CANCELLED, Order.Status.FAILED,
            },
            Order.Status.READY: {
                Order.Status.READY, Order.Status.COMPLETED,
                Order.Status.CANCELLED, Order.Status.FAILED,
            },
            Order.Status.COMPLETED: {Order.Status.COMPLETED},
            Order.Status.CANCELLED: {Order.Status.CANCELLED},
            Order.Status.FAILED: {Order.Status.FAILED},
        }
        # Orders-only businesses can complete directly from preparation.
        # Inventory-tracked orders retain the READY + actual-consumption gate.
        if (
            previous_status == Order.Status.PREPARING
            and new_status == Order.Status.COMPLETED
            and (
                order.inventory_tracking_enabled is False
                or (order.inventory_tracking_enabled is None and not order.business.inventory_enabled)
            )
        ):
            allowed_status_transitions[Order.Status.PREPARING].add(Order.Status.COMPLETED)

        if new_status not in allowed_status_transitions.get(previous_status, set()):
            raise ValidationError({
                "status": f"Transition from {previous_status} to {new_status} is not allowed."
            })
        # A paid order must be refunded through the dedicated financial workflow
        # before it can be cancelled. Keep this guard in the domain service so
        # REST, MCP, and internal callers cannot bypass the financial invariant.
        if (
            new_status == Order.Status.CANCELLED
            and previous_payment_status == Order.PaymentStatus.PAID
        ):
            raise ValidationError({
                "status": (
                    "Paid orders cannot be cancelled until a valid refund has been "
                    "completed through the refund operation."
                )
            })
        if payment_status == Order.PaymentStatus.REFUNDED:
            raise ValidationError({
                "payment_status": "Use the refund operation to record and complete a refund."
            })
        if previous_payment_status == Order.PaymentStatus.REFUNDED and (
            payment_status is not None or payment_method is not None
        ):
            raise ValidationError(
                "A refunded payment cannot be changed through the status update endpoint."
            )
        method_changed = new_method != previous_payment_method
        has_wallet_history = CustomerTransaction.objects.filter(order=order).exists()

        if (
            method_changed
            and previous_payment_method == Order.PaymentMethod.CUSTOMER_ACCOUNT
            and new_method != Order.PaymentMethod.CUSTOMER_ACCOUNT
            and has_wallet_history
            and payment_status is None
        ):
            raise ValidationError({
                "payment_status": (
                    "Set the corrected payment status explicitly to reverse or confirm "
                    "the existing wallet settlement."
                )
            })

        if (
            new_status == Order.Status.CANCELLED
            and new_method == Order.PaymentMethod.CUSTOMER_ACCOUNT
            and payment_status == Order.PaymentStatus.PAID
            and (
                previous_payment_status != Order.PaymentStatus.PAID
                or not has_wallet_history
            )
        ):
            raise ValidationError(
                "A cancelled customer-account order cannot start a new wallet settlement."
            )

        # A payment-method switch does not prove payment on the new method.
        # Preserve paid only when the request explicitly confirms it.
        if (
            method_changed
            and (
                previous_payment_method == Order.PaymentMethod.CUSTOMER_ACCOUNT
                or new_method == Order.PaymentMethod.CUSTOMER_ACCOUNT
            )
            and payment_status is None
            and new_payment_status == Order.PaymentStatus.PAID
        ):
            new_payment_status = Order.PaymentStatus.PENDING

        order.status = new_status
        order.payment_method = new_method
        order.payment_status = new_payment_status
        # Persist the explicit paid state inside this transaction before the
        # authoritative wallet settlement service validates the order.
        order.save(update_fields=["status", "payment_status", "payment_method"])

        if new_status == Order.Status.CONFIRMED:
            if user is None or user.pk is None:
                raise ValidationError("Confirming an order requires an authenticated actor.")
            OrderInventoryService.confirm(order=order, actor_id=user.pk)
        elif new_status == Order.Status.READY and previous_status != Order.Status.READY:
            OrderInventoryService.ensure_consumption_complete(order)
            if user is None or user.pk is None:
                raise ValidationError("Releasing order reservations requires an authenticated actor.")
            OrderInventoryService.release_remaining(
                order=order, actor_id=user.pk, reason="Order is ready; unused reserved stock released"
            )
        elif new_status in (Order.Status.CANCELLED, Order.Status.FAILED) and new_status != previous_status:
            if user is None or user.pk is None:
                raise ValidationError("Releasing order reservations requires an authenticated actor.")
            OrderInventoryService.release_remaining(
                order=order, actor_id=user.pk, reason=f"Order {new_status}"
            )
        elif new_status == Order.Status.COMPLETED and previous_status != Order.Status.COMPLETED:
            OrderInventoryService.ensure_consumption_complete(order)

        # Reconcile only when payment state or payment method was explicitly
        # changed. Completion alone never charges a wallet.
        reconciliation_requested = payment_status is not None or method_changed
        if reconciliation_requested and (
            previous_payment_method == Order.PaymentMethod.CUSTOMER_ACCOUNT
            or new_method == Order.PaymentMethod.CUSTOMER_ACCOUNT
            or has_wallet_history
        ):
            target_amount = OrderService._wallet_target(order)
            OrderService._reconcile_order_settlement(
                order=order,
                business=business,
                target_amount=target_amount,
                previous_payment_status=(
                    previous_payment_status
                    if previous_payment_method == Order.PaymentMethod.CUSTOMER_ACCOUNT
                    else None
                ),
            )

        if order.status != previous_status:
            OrderStatusHistory.objects.create(
                business=business,
                order_id_snapshot=order.pk,
                from_status=previous_status,
                to_status=order.status,
                actor=user,
            )

        OrderService._record_payment_event(
            business=business, order=order, user=user,
            event_type=OrderPaymentEvent.EventType.PAYMENT_UPDATED,
            before_status=previous_payment_status, after_status=order.payment_status,
            before_method=previous_payment_method, after_method=order.payment_method,
            before_total=order.total_amount, after_total=order.total_amount,
            metadata={"order_status_before": previous_status, "order_status_after": order.status},
        )

        if (
            order.status != previous_status
            or order.payment_status != previous_payment_status
            or order.payment_method != previous_payment_method
        ):
            if order.status == Order.Status.COMPLETED and order.status != previous_status:
                action = ActivityLog.Action.ORDER_COMPLETED
                title = "سفارش تکمیل شد"
            elif order.status == Order.Status.CANCELLED and order.status != previous_status:
                action = ActivityLog.Action.ORDER_CANCELLED
                title = "سفارش لغو شد"
            else:
                action = ActivityLog.Action.UPDATE
                title = "سفارش یا پرداخت به‌روزرسانی شد"

            changed = []
            if order.status != previous_status:
                changed.append("وضعیت سفارش")
            if order.payment_status != previous_payment_status:
                changed.append("وضعیت پرداخت")
            if order.payment_method != previous_payment_method:
                changed.append("روش پرداخت")
            activity_description = (
                f"سفارش شماره {order.id} به‌روزرسانی شد: {', '.join(changed)}."
            )

            ActivityLogService.record(
                business=business,
                user=user,
                action=action,
                title=title,
                description=activity_description,
                entity_type="order",
                entity_id=order.id,
            )

        return order

    @staticmethod
    def _currency_minor_unit_exponent(currency):
        """ISO 4217 minor-unit exponent for supported currency codes."""
        if currency in {"BIF", "CLP", "DJF", "GNF", "ISK", "JPY", "KMF", "KRW", "PYG", "RWF", "UGX", "UYI", "VND", "VUV", "XAF", "XOF", "XPF"}:
            return 0
        if currency in {"BHD", "IQD", "JOD", "KWD", "LYD", "OMR", "TND"}:
            return 3
        if currency in {"CLF", "UYW"}:
            return 4
        # ISO 4217 default minor unit for the remaining active codes.
        return 2

    @staticmethod
    def _amount_minor_units(amount, currency):
        exponent = OrderService._currency_minor_unit_exponent(currency)
        multiplier = Decimal(10) ** exponent
        scaled = Decimal(amount) * multiplier
        if scaled != scaled.to_integral_value():
            raise ValidationError({
                "amount_minor": "The order total cannot be represented exactly in this currency's minor unit."
            })
        return int(scaled)

    @staticmethod
    def _in_person_payment_fingerprint(*, business_id, order_id, method, amount_minor, reference):
        payload = {
            "business_id": business_id,
            "order_id": order_id,
            "method": method,
            "amount_minor": amount_minor,
            "reference": reference or "",
            "source": "STAFF",
        }
        canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()

    @staticmethod
    def record_in_person_payment(*, business, order_id, user, idempotency_key, method,
                                 amount_minor, reference=""):
        """Record a full cash/card receipt without moving funds or invoking wallet logic."""
        fingerprint = OrderService._in_person_payment_fingerprint(
            business_id=business.pk,
            order_id=order_id,
            method=method,
            amount_minor=amount_minor,
            reference=reference,
        )
        try:
            return OrderService._record_in_person_payment_transaction(
                business=business,
                order_id=order_id,
                user=user,
                idempotency_key=idempotency_key,
                method=method,
                amount_minor=amount_minor,
                reference=reference,
                fingerprint=fingerprint,
            )
        except IntegrityError:
            existing = OrderPaymentEvent.objects.filter(
                business=business,
                idempotency_key=idempotency_key,
                event_type=OrderPaymentEvent.EventType.PAYMENT_SETTLED,
            ).first()
            if existing is None:
                raise
            if existing.payload_fingerprint != fingerprint:
                raise ValidationError({"idempotency_key": "This key was already used with a different payment receipt."})
            order = Order.objects.get(pk=existing.order_id_snapshot, business=business)
            return order, existing

    @staticmethod
    @transaction.atomic
    def _record_in_person_payment_transaction(*, business, order_id, user, idempotency_key,
                                              method, amount_minor, reference, fingerprint):
        if user is None or user.pk is None:
            raise ValidationError("An authenticated restaurant operator is required.")
        if method not in (Order.PaymentMethod.CASH, Order.PaymentMethod.CARD):
            raise ValidationError({"method": "Only CASH and CARD receipts are supported."})
        if type(amount_minor) is not int or amount_minor <= 0:
            raise ValidationError({"amount_minor": "Provide a positive integer minor-unit amount."})
        if not isinstance(reference, str) or len(reference) > 128:
            raise ValidationError({"reference": "Receipt reference must be at most 128 characters."})

        order = Order.objects.select_for_update().filter(
            pk=order_id, business_id=business.pk
        ).first()
        if order is None:
            raise ValidationError("The order is unavailable.")
        existing = OrderPaymentEvent.objects.filter(
            business=business,
            idempotency_key=idempotency_key,
            event_type=OrderPaymentEvent.EventType.PAYMENT_SETTLED,
        ).first()
        if existing is not None:
            if existing.payload_fingerprint != fingerprint:
                raise ValidationError({"idempotency_key": "This key was already used with a different payment receipt."})
            return order, existing

        if not order.currency:
            raise ValidationError({"currency": "Legacy orders without a currency snapshot cannot be settled."})
        if order.status in (Order.Status.CANCELLED, Order.Status.FAILED):
            raise ValidationError({"order_id": "Cancelled or failed orders cannot be settled."})
        if order.payment_status == Order.PaymentStatus.REFUNDED:
            raise ValidationError({"order_id": "Refunded orders cannot be settled again."})
        if order.payment_status == Order.PaymentStatus.PAID:
            raise ValidationError({"order_id": "This order is already settled."})
        if order.payment_status == Order.PaymentStatus.FAILED:
            raise ValidationError({
                "order_id": "Failed payments require explicit reconciliation before a new receipt can be recorded."
            })
        if order.payment_status not in (
            Order.PaymentStatus.PENDING,
            Order.PaymentStatus.UNPAID,
        ):
            raise ValidationError({"order_id": "The current payment state cannot be settled."})

        expected_minor = OrderService._amount_minor_units(order.total_amount, order.currency)
        if amount_minor != expected_minor:
            raise ValidationError({
                "amount_minor": "The receipt amount must exactly match the outstanding order total."
            })

        before_status = order.payment_status
        before_method = order.payment_method
        order.payment_method = method
        order.payment_status = Order.PaymentStatus.PAID
        order.save(update_fields=["payment_method", "payment_status"])
        event = OrderPaymentEvent.objects.create(
            business=business,
            order_id_snapshot=order.pk,
            event_type=OrderPaymentEvent.EventType.PAYMENT_SETTLED,
            from_payment_status=before_status,
            to_payment_status=Order.PaymentStatus.PAID,
            from_payment_method=before_method,
            to_payment_method=method,
            from_total_amount=order.total_amount,
            to_total_amount=order.total_amount,
            amount_minor=amount_minor,
            currency=order.currency,
            source="STAFF",
            reference=reference or "",
            idempotency_key=idempotency_key,
            payload_fingerprint=fingerprint,
            metadata={"receipt_source": "STAFF"},
            actor=user,
        )
        return order, event

    @staticmethod
    @transaction.atomic
    def pay_order(*, order, business, user=None):
        """Explicitly settle an order to its current total, idempotently."""
        order = Order.objects.select_for_update().get(pk=order.pk, business=business)
        if order.payment_method != Order.PaymentMethod.CUSTOMER_ACCOUNT:
            raise ValidationError("Customer account payment method is required.")
        if order.payment_status == Order.PaymentStatus.REFUNDED:
            raise ValidationError("A refunded order cannot be charged again.")
        if (
            order.status == Order.Status.CANCELLED
            and order.payment_status != Order.PaymentStatus.PAID
        ):
            raise ValidationError(
                "A cancelled customer-account order cannot start a wallet settlement."
            )
        if not order.customer_id or order.customer.business_id != business.id:
            raise ValidationError("A customer belonging to this business is required.")
        previous_payment_status = order.payment_status
        order.payment_status = Order.PaymentStatus.PAID
        order.save(update_fields=["payment_status"])
        OrderService._record_payment_event(
            business=business, order=order, user=user,
            event_type=OrderPaymentEvent.EventType.PAYMENT_SETTLED,
            before_status=previous_payment_status, after_status=order.payment_status,
            before_method=order.payment_method, after_method=order.payment_method,
            before_total=order.total_amount, after_total=order.total_amount,
        )
        OrderService._reconcile_order_settlement(
            order=order,
            business=business,
            target_amount=OrderService._wallet_target(order),
            previous_payment_status=previous_payment_status,
        )
        return order

    @staticmethod
    def refund_order(
        *, business, order_id, user, idempotency_key, reason, reference="",
        amount=None, confirm_external_refund=False,
        expected_refund_amount_minor=None, expected_refund_currency=None,
        expected_original_payment_event_id=None,
    ):
        try:
            return OrderService._refund_order_transaction(
                business=business,
                order_id=order_id,
                user=user,
                idempotency_key=idempotency_key,
                reason=reason,
                reference=reference,
                amount=amount,
                confirm_external_refund=confirm_external_refund,
                expected_refund_amount_minor=expected_refund_amount_minor,
                expected_refund_currency=expected_refund_currency,
                expected_original_payment_event_id=expected_original_payment_event_id,
            )
        except IntegrityError:
            # The key is unique across refunds. If a concurrent request claimed
            # it first, resolve it after this transaction has rolled back so
            # clients receive the original result or a clear conflict error.
            existing = OrderRefund.objects.filter(
                idempotency_key=idempotency_key
            ).first()
            if existing is None:
                raise
            return OrderService._get_idempotent_refund(
                existing=existing,
                business=business,
                order_id=order_id,
                reason=reason,
                reference=reference,
                amount=amount,
                confirm_external_refund=confirm_external_refund,
                expected_refund_amount_minor=expected_refund_amount_minor,
                expected_refund_currency=expected_refund_currency,
                expected_original_payment_event_id=expected_original_payment_event_id,
            )

    @staticmethod
    @transaction.atomic
    def _refund_order_transaction(
        *, business, order_id, user, idempotency_key, reason, reference="",
        amount=None, confirm_external_refund=False,
        expected_refund_amount_minor=None, expected_refund_currency=None,
        expected_original_payment_event_id=None,
    ):
        """Record a full refund; cash/card completion is an explicit manual attestation."""
        existing = OrderRefund.objects.select_for_update().filter(
            idempotency_key=idempotency_key
        ).first()
        if existing:
            return OrderService._get_idempotent_refund(
                existing=existing,
                business=business,
                order_id=order_id,
                reason=reason,
                reference=reference,
                amount=amount,
                confirm_external_refund=confirm_external_refund,
                expected_refund_amount_minor=expected_refund_amount_minor,
                expected_refund_currency=expected_refund_currency,
                expected_original_payment_event_id=expected_original_payment_event_id,
            )

        order = get_object_or_404(
            Order.objects.select_for_update(), id=order_id, business=business
        )
        existing = OrderRefund.objects.select_for_update().filter(
            idempotency_key=idempotency_key
        ).first()
        if existing:
            return OrderService._get_idempotent_refund(
                existing=existing,
                business=business,
                order_id=order.id,
                reason=reason,
                reference=reference,
                amount=amount,
                confirm_external_refund=confirm_external_refund,
                expected_refund_amount_minor=expected_refund_amount_minor,
                expected_refund_currency=expected_refund_currency,
                expected_original_payment_event_id=expected_original_payment_event_id,
            )

        if order.payment_status == Order.PaymentStatus.REFUNDED:
            raise ValidationError("This payment is already refunded.")
        if order.payment_status != Order.PaymentStatus.PAID:
            raise ValidationError("Only a confirmed paid order can be refunded.")
        if not isinstance(reason, str) or not reason.strip() or len(reason) > 500:
            raise ValidationError({"reason": "A refund reason of at most 500 characters is required."})
        if not isinstance(reference, str) or len(reference) > 128:
            raise ValidationError({"reference": "Refund reference must be a string of at most 128 characters."})
        if type(confirm_external_refund) is not bool:
            raise ValidationError({"confirm_external_refund": "Provide a boolean external refund attestation."})
        if not order.currency:
            raise ValidationError({
                "currency": (
                    "Legacy orders without a currency snapshot cannot be refunded "
                    "until their financial currency is explicitly reconciled."
                )
            })

        wallet_method = order.payment_method == Order.PaymentMethod.CUSTOMER_ACCOUNT
        original_payment_event = None
        external_refund_confirmed = False
        if wallet_method:
            if confirm_external_refund:
                raise ValidationError({
                    "confirm_external_refund": (
                        "External refund confirmation is only valid for cash/card refunds."
                    )
                })
            settlement_amount, _ = OrderService._validated_order_settlement(
                order=order, business=business
            )
            if not order.customer_id or settlement_amount <= 0:
                raise ValidationError(
                    "No valid outstanding wallet settlement exists to refund."
                )
            refund_amount = settlement_amount
            if amount is not None and Decimal(str(amount)) != refund_amount:
                raise ValidationError({"amount": "Wallet refunds use the outstanding ledger amount."})
        elif order.payment_method in (Order.PaymentMethod.CASH, Order.PaymentMethod.CARD):
            if user is None or user.pk is None:
                raise ValidationError(
                    "An authenticated restaurant operator is required to attest a cash/card refund."
                )
            if confirm_external_refund is not True:
                raise ValidationError({
                    "confirm_external_refund": (
                        "Confirm that the full refund has already been completed "
                        "outside EatHub before recording it."
                    )
                })
            refund_reference = (reference or "").strip()
            if not refund_reference:
                raise ValidationError({
                    "reference": "An external cash/card refund receipt reference is required."
                })
            if len(refund_reference) > 128:
                raise ValidationError({"reference": "Refund reference must be at most 128 characters."})

            receipts = list(
                OrderPaymentEvent.objects.select_for_update().filter(
                    business=business,
                    order_id_snapshot=order.pk,
                    event_type=OrderPaymentEvent.EventType.PAYMENT_SETTLED,
                    to_payment_status=Order.PaymentStatus.PAID,
                    to_payment_method=order.payment_method,
                    source="STAFF",
                    currency=order.currency,
                    amount_minor__gt=0,
                ).order_by("pk")[:2]
            )
            if len(receipts) != 1:
                raise ValidationError({
                    "payment_method": (
                        "A cash/card refund requires exactly one immutable, typed "
                        "original payment receipt for this order."
                    )
                })
            original_payment_event = receipts[0]
            if original_payment_event.to_total_amount is None or (
                OrderService._amount_minor_units(
                    original_payment_event.to_total_amount,
                    original_payment_event.currency,
                ) != original_payment_event.amount_minor
            ):
                raise ValidationError({
                    "payment_method": "The original payment receipt amount is inconsistent and requires reconciliation."
                })
            refund_amount = Decimal(original_payment_event.amount_minor).scaleb(
                -OrderService._currency_minor_unit_exponent(original_payment_event.currency)
            )
            if amount is not None and Decimal(str(amount)) != refund_amount:
                raise ValidationError({
                    "amount": "Cash/card refunds must equal the original immutable payment receipt amount."
                })
            external_refund_confirmed = True
        else:
            raise ValidationError({"payment_method": "The order payment method cannot be refunded."})

        refund_amount_minor = OrderService._amount_minor_units(
            refund_amount, order.currency
        )
        snapshot_supplied = any(value is not None for value in (
            expected_refund_amount_minor,
            expected_refund_currency,
            expected_original_payment_event_id,
        ))
        if snapshot_supplied and (
            type(expected_refund_amount_minor) is not int
            or expected_refund_amount_minor < 1
            or expected_refund_currency != order.currency
            or expected_original_payment_event_id != (
                original_payment_event.pk if original_payment_event else None
            )
            or expected_refund_amount_minor != refund_amount_minor
        ):
            raise ValidationError({
                "confirmation": (
                    "The refundable amount, currency or original receipt changed "
                    "after approval. Request a new refund confirmation."
                )
            })
        refund = OrderRefund.objects.create(
            order=order,
            business=business,
            customer=order.customer,
            payment_method=order.payment_method,
            amount=refund_amount,
            currency=order.currency,
            amount_minor=refund_amount_minor,
            original_payment_event=original_payment_event,
            external_refund_confirmed=external_refund_confirmed,
            reason=reason.strip(),
            reference=(reference or "").strip(),
            idempotency_key=idempotency_key,
            actor=user,
        )

        if wallet_method:
            OrderService._reconcile_order_settlement(
                order=order,
                business=business,
                target_amount=Decimal("0"),
                previous_payment_status=Order.PaymentStatus.PAID,
                refund=refund,
            )

        # Refunds cancel the order through this path rather than update_status;
        # release only the outstanding hold. Posted consumption remains in the
        # append-only inventory ledger. This joins the refund transaction so a
        # failed release also rolls back the refund and wallet reconciliation.
        OrderInventoryService.release_remaining(
            order=order,
            actor_id=user.pk if user is not None else None,
            reason="Order refunded; remaining reservation released",
        )

        previous_order_status = order.status
        previous_payment_status = order.payment_status
        previous_payment_method = order.payment_method
        previous_total_amount = order.total_amount
        order.status = Order.Status.CANCELLED
        order.payment_status = Order.PaymentStatus.REFUNDED
        order.save(update_fields=["status", "payment_status"])
        OrderPaymentEvent.objects.create(
            business=business,
            order_id_snapshot=order.pk,
            event_type=OrderPaymentEvent.EventType.PAYMENT_REFUNDED,
            from_payment_status=previous_payment_status,
            to_payment_status=order.payment_status,
            from_payment_method=previous_payment_method,
            to_payment_method=order.payment_method,
            from_total_amount=previous_total_amount,
            to_total_amount=order.total_amount,
            amount_minor=refund_amount_minor,
            currency=order.currency,
            source="STAFF" if external_refund_confirmed else "WALLET",
            reference=refund.reference,
            metadata={
                "refund_id": refund.pk,
                "refund_amount": str(refund_amount),
                "reason": refund.reason,
                "reference": refund.reference,
                "original_payment_event_id": (
                    original_payment_event.pk if original_payment_event else None
                ),
                "external_refund_confirmed": external_refund_confirmed,
            },
            actor=user,
        )
        if previous_order_status != Order.Status.CANCELLED:
            OrderStatusHistory.objects.create(
                business=business,
                order_id_snapshot=order.pk,
                from_status=previous_order_status,
                to_status=Order.Status.CANCELLED,
                actor=user,
            )
        ActivityLogService.record(
            business=business,
            user=user,
            action=ActivityLog.Action.ORDER_REFUNDED,
            title="بازپرداخت سفارش ثبت شد",
            description=(
                f"سفارش شماره {order.id}؛ مبلغ {refund_amount}؛ "
                f"روش {order.payment_method}؛ علت: {refund.reason}؛ "
                f"مرجع: {refund.reference or 'ندارد'}."
            ),
            entity_type="order",
            entity_id=order.id,
        )
        return refund

    @staticmethod
    def _get_idempotent_refund(
        *, existing, business, order_id, reason, reference, amount,
        confirm_external_refund, expected_refund_amount_minor=None,
        expected_refund_currency=None, expected_original_payment_event_id=None,
    ):
        if existing.business_id != business.id or existing.order_id != order_id:
            raise ValidationError({"idempotency_key": "This key belongs to another refund."})

        amount_matches = (
            Decimal(str(amount)) == existing.amount
            if amount is not None
            else True
        )
        snapshot_supplied = any(value is not None for value in (
            expected_refund_amount_minor,
            expected_refund_currency,
            expected_original_payment_event_id,
        ))
        snapshot_matches = (
            not snapshot_supplied
            or (
                type(expected_refund_amount_minor) is int
                and expected_refund_amount_minor > 0
                and existing.amount_minor == expected_refund_amount_minor
                and existing.currency == expected_refund_currency
                and existing.original_payment_event_id == expected_original_payment_event_id
            )
        )
        same_request = (
            existing.reason == (reason or "").strip()
            and existing.reference == (reference or "").strip()
            and amount_matches
            and confirm_external_refund == existing.external_refund_confirmed
            and snapshot_matches
        )
        if not same_request:
            raise ValidationError({
                "idempotency_key": "This key was already used with different refund parameters."
            })
        return existing

    @staticmethod
    def _wallet_target(order):
        if (
            order.payment_method == Order.PaymentMethod.CUSTOMER_ACCOUNT
            and order.payment_status == Order.PaymentStatus.PAID
        ):
            amount = Decimal(str(order.total_amount))
            if amount <= 0:
                raise ValidationError("Order total must be positive for wallet settlement.")
            return amount
        return Decimal("0")

    @staticmethod
    @transaction.atomic
    def _reconcile_order_settlement(
        *, order, business, target_amount, previous_payment_status=None, refund=None
    ):
        order = Order.objects.select_for_update().get(pk=order.pk, business=business)
        target_amount = Decimal(str(target_amount))
        if target_amount < 0:
            raise ValidationError("Wallet settlement target cannot be negative.")

        settled_amount, transactions = OrderService._validated_order_settlement(
            order=order, business=business
        )
        if not order.customer_id and (target_amount > 0 or transactions):
            raise ValidationError(
                "A customer belonging to this business is required to reconcile this wallet ledger."
            )
        if not order.customer_id:
            return order

        if settled_amount < 0:
            raise ValidationError(
                "Order wallet credits exceed its recorded charges. Review the order ledger before retrying."
            )
        if (
            previous_payment_status == Order.PaymentStatus.PAID
            and settled_amount == 0
            and target_amount > 0
        ):
            raise ValidationError(
                "Order is marked paid but has no valid wallet settlement. Review its ledger before retrying."
            )

        difference = target_amount - settled_amount
        if difference > 0:
            WalletService.settle_order(
                business=business,
                order_id=order.id,
                customer=order.customer,
                amount=difference,
                expected_settled_amount=settled_amount,
            )
        elif difference < 0:
            if refund is None:
                raise ValidationError(
                    "Reducing an existing wallet settlement requires the explicit refund operation."
                )
            WalletService.record_refund_credit(
                business=business,
                refund=refund,
                expected_settled_amount=settled_amount,
                description=f"Order #{order.id} settlement credit",
            )

        return order

    @staticmethod
    def _validated_order_settlement(*, order, business):
        # Sales owns Order state; Financial owns wallet ledger validation.
        return WalletService.validated_order_settlement(
            business=business,
            order_id=order.id,
            customer_id=order.customer_id,
        )
