from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from threading import Event
from unittest.mock import patch
from uuid import uuid4

from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import DatabaseError, close_old_connections, connection, transaction
from django.test import TestCase, TransactionTestCase, skipUnlessDBFeature
from rest_framework.exceptions import ValidationError

from accounts.infrastructure.django.business_profile_update_repository import (
    DjangoBusinessProfileUpdateRepository,
)
from accounts.models import Business, User
from core.models import ActivityLog
from products.application.create_order_data import CreateOrderData, CreateOrderItemData
from products.infrastructure.django.create_order_repository import DjangoCreateOrderRepository
from products.models import Menu, MenuItem, Order, OrderItem, OrderStatusHistory
from products.services.order_service import OrderService


class DjangoCreateOrderRepositoryTests(TestCase):
    def setUp(self):
        self.business = Business.objects.create(name="Create Order Business")
        self.other_business = Business.objects.create(name="Other Create Order Business")
        self.actor = User.objects.create_user(
            email="create-order@example.test", password="test-password", name="Order Actor"
        )
        self.menu = Menu.objects.create(
            business=self.business, name="Main", category="Test", is_active=True
        )
        self.menu_item = MenuItem.objects.create(
            business=self.business, menu=self.menu, name="Dish",
            price=Decimal("12.50"), is_available=True,
        )
        self.repository = DjangoCreateOrderRepository()

    def data(self, key=None, quantity=2, menu_item_id=None):
        return CreateOrderData(
            idempotency_key=str(key or uuid4()),
            customer_id=None,
            table=4,
            order_type=Order.OrderType.TAKEAWAY,
            notes="No onions",
            items=(CreateOrderItemData(
                menu_item_id=menu_item_id or self.menu_item.pk,
                quantity=quantity,
                notes="Extra hot",
            ),),
        )

    def test_create_preserves_order_item_snapshots_totals_history_and_audit(self):
        order_id = self.repository.create_order(
            business_id=self.business.pk, actor_id=self.actor.pk, data=self.data()
        )
        order = Order.objects.get(pk=order_id)
        item = OrderItem.objects.get(order=order)

        self.assertEqual(order.subtotal, Decimal("25.00"))
        self.assertIsNone(order.currency_code)
        self.assertEqual(order.total_amount, Decimal("25.00"))
        self.assertEqual(item.menu_item_name, "Dish")
        self.assertEqual(item.unit_price, Decimal("12.50"))
        self.assertEqual(item.total_price, Decimal("25.00"))
        self.assertEqual(item.notes, "Extra hot")
        self.assertEqual(
            OrderStatusHistory.objects.get(order_id_snapshot=order_id).to_status,
            Order.Status.PENDING,
        )
        activity = ActivityLog.objects.get(entity_type="order", entity_id=order_id)
        self.assertEqual(activity.business_id, self.business.pk)
        self.assertEqual(activity.user_id, self.actor.pk)
        self.assertEqual(activity.action, ActivityLog.Action.ORDER_CREATED)

    def test_same_idempotency_key_and_payload_replays_existing_order(self):
        data = self.data()
        first = self.repository.create_order(
            business_id=self.business.pk, actor_id=self.actor.pk, data=data
        )
        replay = self.repository.create_order(
            business_id=self.business.pk, actor_id=self.actor.pk, data=data
        )
        self.assertEqual(first, replay)
        self.assertEqual(Order.objects.filter(business=self.business).count(), 1)
        self.assertEqual(OrderItem.objects.filter(order_id=first).count(), 1)

    def test_reusing_idempotency_key_with_different_payload_is_rejected(self):
        key = str(uuid4())
        self.repository.create_order(
            business_id=self.business.pk, actor_id=self.actor.pk, data=self.data(key=key)
        )
        with self.assertRaises(ValidationError):
            self.repository.create_order(
                business_id=self.business.pk, actor_id=self.actor.pk,
                data=self.data(key=key, quantity=3),
            )

    def test_foreign_tenant_menu_item_is_rejected_without_creating_order(self):
        foreign_menu = Menu.objects.create(
            business=self.other_business, name="Foreign", category="Test", is_active=True
        )
        foreign_item = MenuItem.objects.create(
            business=self.other_business, menu=foreign_menu, name="Foreign Dish",
            price=Decimal("5.00"), is_available=True,
        )
        with self.assertRaises(ValidationError):
            self.repository.create_order(
                business_id=self.business.pk, actor_id=self.actor.pk,
                data=self.data(menu_item_id=foreign_item.pk),
            )
        self.assertFalse(Order.objects.filter(business=self.business).exists())


    def test_order_currency_is_snapshotted_from_business(self):
        self.business.currency_code = "EUR"
        self.business.save(update_fields=["currency_code"])

        order_id = self.repository.create_order(
            business_id=self.business.pk, actor_id=self.actor.pk, data=self.data()
        )

        self.assertEqual(Order.objects.get(pk=order_id).currency_code, "EUR")

    def test_zero_and_three_minor_unit_currencies_are_rejected(self):
        for currency_code in ("JPY", "BHD"):
            with self.subTest(currency_code=currency_code):
                self.business.currency_code = currency_code
                self.business.save(update_fields=["currency_code"])
                with self.assertRaises(ValidationError):
                    self.repository.create_order(
                        business_id=self.business.pk, actor_id=self.actor.pk, data=self.data()
                    )
                self.assertFalse(Order.objects.filter(business=self.business).exists())

    def test_legacy_order_service_also_snapshots_currency_and_rejects_unsupported_precision(self):
        self.business.currency_code = "EUR"
        self.business.save(update_fields=["currency_code"])
        validated_data = {
            "customer": None,
            "table": 4,
            "order_type": Order.OrderType.TAKEAWAY,
            "notes": "Legacy path",
            "items": [{"menu_item_id": self.menu_item.pk, "quantity": 2}],
        }
        created = OrderService._create_order_transaction(
            business=self.business,
            validated_data=validated_data,
            user=self.actor,
            idempotency_key=uuid4(),
            payload_fingerprint="legacy-test-fingerprint",
        )
        self.assertEqual(created.currency_code, "EUR")

        self.business.currency_code = "JPY"
        self.business.save(update_fields=["currency_code"])
        with self.assertRaises(ValidationError):
            OrderService._create_order_transaction(
                business=self.business,
                validated_data=validated_data,
                user=self.actor,
                idempotency_key=uuid4(),
                payload_fingerprint="legacy-test-fingerprint-2",
            )


    def test_order_currency_snapshot_cannot_be_changed_after_creation(self):
        self.business.currency_code = "EUR"
        self.business.save(update_fields=["currency_code"])
        order_id = self.repository.create_order(
            business_id=self.business.pk, actor_id=self.actor.pk, data=self.data()
        )
        order = Order.objects.get(pk=order_id)
        order.currency_code = "USD"
        with self.assertRaises(DjangoValidationError):
            order.save(update_fields=["currency_code"])

        if connection.vendor == "postgresql":
            with self.assertRaises(DatabaseError):
                with transaction.atomic():
                    Order.objects.filter(pk=order_id).update(currency_code="USD")



@skipUnlessDBFeature("has_select_for_update")
class BusinessCurrencyOrderCreationConcurrencyTests(TransactionTestCase):
    reset_sequences = True

    def setUp(self):
        self.business = Business.objects.create(
            name="Currency Concurrency Business", currency_code="EUR"
        )
        self.actor = User.objects.create_user(
            email="currency-concurrency@example.test",
            password="test-password",
            name="Currency Concurrency Actor",
            number="currency-concurrency",
        )
        menu = Menu.objects.create(
            business=self.business, name="Concurrency Menu",
            category="Test", is_active=True,
        )
        self.menu_item = MenuItem.objects.create(
            business=self.business, menu=menu, name="Concurrency Dish",
            price=Decimal("10.00"), is_available=True,
        )

    def test_order_creation_waits_for_inflight_business_currency_update(self):
        currency_update_locked = Event()
        release_currency_update = Event()
        order_started = Event()
        order_finished = Event()
        original_save = Business.save

        def block_currency_save(instance, *args, **kwargs):
            update_fields = kwargs.get("update_fields") or ()
            if instance.pk == self.business.pk and "currency_code" in update_fields:
                currency_update_locked.set()
                if not release_currency_update.wait(timeout=10):
                    raise TimeoutError("Timed out waiting to release currency update.")
            return original_save(instance, *args, **kwargs)

        def update_currency():
            close_old_connections()
            try:
                return DjangoBusinessProfileUpdateRepository().update_profile(
                    business_id=self.business.pk,
                    changes={"currency_code": "USD"},
                )
            finally:
                close_old_connections()

        def create_order():
            close_old_connections()
            try:
                order_started.set()
                return DjangoCreateOrderRepository().create_order(
                    business_id=self.business.pk,
                    actor_id=self.actor.pk,
                    data=CreateOrderData(
                        idempotency_key=str(uuid4()),
                        customer_id=None,
                        table=None,
                        order_type="takeaway",
                        notes=None,
                        items=(CreateOrderItemData(
                            menu_item_id=self.menu_item.pk, quantity=1
                        ),),
                    ),
                )
            finally:
                order_finished.set()
                close_old_connections()

        with ThreadPoolExecutor(max_workers=2) as executor:
            with patch.object(Business, "save", new=block_currency_save):
                update_future = executor.submit(update_currency)
                self.assertTrue(currency_update_locked.wait(timeout=5))
                order_future = executor.submit(create_order)
                self.assertTrue(order_started.wait(timeout=5))
                self.assertFalse(
                    order_finished.wait(timeout=0.25),
                    "Order creation must wait while the currency update holds the Business row lock.",
                )
                release_currency_update.set()
                update_future.result(timeout=10)
                order_id = order_future.result(timeout=10)

        order = Order.objects.get(pk=order_id)
        self.business.refresh_from_db()
        self.assertEqual(self.business.currency_code, "USD")
        self.assertEqual(order.currency_code, "USD")
