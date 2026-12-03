from unittest import TestCase

from django.test import TestCase as DjangoTestCase

from accounts.models import Business, User
from core.models import ActivityLog
from products.application.delete_order import DeleteOrder
from products.application.order_deletion import (
    FINANCIAL_HISTORY_MESSAGE,
    INVENTORY_HISTORY_MESSAGE,
    OrderDeletionBlocked,
    OrderDeletionSnapshot,
)
from products.infrastructure.django.order_delete_repository import (
    DjangoOrderDeleteRepository,
)
from products.models import Order


class FakeOrderDeleteRepository:
    def __init__(self, snapshot):
        self.snapshot = snapshot
        self.calls = []

    def get_deletion_snapshot(self, **kwargs):
        self.calls.append(("get", kwargs))
        return self.snapshot

    def record_delete_activity(self, **kwargs):
        self.calls.append(("audit", kwargs))

    def delete_order(self, **kwargs):
        self.calls.append(("delete", kwargs))
        return True


class DeleteOrderUseCaseTests(TestCase):
    def setUp(self):
        self.snapshot = OrderDeletionSnapshot(
            status="pending",
            payment_status="unpaid",
            has_inventory_history=False,
            has_wallet_transactions=False,
        )

    def test_deletes_using_scalar_ids_and_records_audit_before_delete(self):
        repository = FakeOrderDeleteRepository(self.snapshot)

        deleted = DeleteOrder(repository).execute(
            business_id=17,
            order_id=23,
            actor_id=31,
        )

        self.assertTrue(deleted)
        self.assertEqual(
            [call[0] for call in repository.calls],
            ["get", "audit", "delete"],
        )
        self.assertEqual(
            repository.calls[1][1],
            {"business_id": 17, "order_id": 23, "actor_id": 31},
        )

    def test_missing_order_returns_false_without_side_effects(self):
        repository = FakeOrderDeleteRepository(None)

        self.assertFalse(
            DeleteOrder(repository).execute(business_id=17, order_id=23)
        )
        self.assertEqual([call[0] for call in repository.calls], ["get"])

    def test_inventory_history_blocks_delete(self):
        repository = FakeOrderDeleteRepository(
            OrderDeletionSnapshot("cancelled", "unpaid", True, False)
        )

        with self.assertRaisesMessage(OrderDeletionBlocked, INVENTORY_HISTORY_MESSAGE):
            DeleteOrder(repository).execute(business_id=17, order_id=23)

        self.assertEqual([call[0] for call in repository.calls], ["get"])

    def test_non_deletable_status_blocks_delete(self):
        repository = FakeOrderDeleteRepository(
            OrderDeletionSnapshot("confirmed", "unpaid", False, False)
        )

        with self.assertRaisesMessage(OrderDeletionBlocked, INVENTORY_HISTORY_MESSAGE):
            DeleteOrder(repository).execute(business_id=17, order_id=23)

    def test_settled_payment_or_wallet_history_blocks_delete(self):
        for payment_status, has_transactions in (
            ("paid", False),
            ("unpaid", True),
            ("unknown_legacy_state", False),
        ):
            with self.subTest(payment_status=payment_status, has_transactions=has_transactions):
                repository = FakeOrderDeleteRepository(
                    OrderDeletionSnapshot(
                        "pending", payment_status, False, has_transactions
                    )
                )
                with self.assertRaisesMessage(
                    OrderDeletionBlocked, FINANCIAL_HISTORY_MESSAGE
                ):
                    DeleteOrder(repository).execute(business_id=17, order_id=23)
                self.assertEqual([call[0] for call in repository.calls], ["get"])


class DjangoOrderDeleteRepositoryTests(DjangoTestCase):
    def setUp(self):
        self.business = Business.objects.create(name="Delete Order Business")
        self.other_business = Business.objects.create(name="Other Delete Order Business")
        self.user = User.objects.create_user(
            email="delete-order@example.com",
            password="password",
            name="Delete Order User",
            number="delete-order-user",
        )
        self.repository = DjangoOrderDeleteRepository()

    def create_order(self, **kwargs):
        return Order.objects.create(
            business=self.business,
            order_type=Order.OrderType.TAKEAWAY,
            **kwargs,
        )

    def test_tenant_scoped_delete_records_existing_activity_log_contract(self):
        order = self.create_order(payment_status=Order.PaymentStatus.UNPAID)

        deleted = DeleteOrder(self.repository).execute(
            business_id=self.business.pk,
            order_id=order.pk,
            actor_id=self.user.pk,
        )

        self.assertTrue(deleted)
        self.assertFalse(Order.objects.filter(pk=order.pk).exists())
        activity = ActivityLog.objects.get(entity_type="order", entity_id=order.pk)
        self.assertEqual(activity.business_id, self.business.pk)
        self.assertEqual(activity.user_id, self.user.pk)
        self.assertEqual(activity.action, ActivityLog.Action.DELETE)
        self.assertEqual(activity.title, "سفارش حذف شد")
        self.assertEqual(activity.description, f"سفارش شماره {order.pk} حذف شد.")

    def test_foreign_tenant_order_is_not_visible_or_deleted(self):
        order = Order.objects.create(
            business=self.other_business,
            order_type=Order.OrderType.TAKEAWAY,
            payment_status=Order.PaymentStatus.UNPAID,
        )

        self.assertFalse(
            DeleteOrder(self.repository).execute(
                business_id=self.business.pk,
                order_id=order.pk,
            )
        )
        self.assertTrue(Order.objects.filter(pk=order.pk).exists())
        self.assertFalse(ActivityLog.objects.filter(entity_type="order", entity_id=order.pk).exists())

    def test_paid_order_is_preserved(self):
        order = self.create_order(payment_status=Order.PaymentStatus.PAID)

        with self.assertRaises(OrderDeletionBlocked):
            DeleteOrder(self.repository).execute(
                business_id=self.business.pk,
                order_id=order.pk,
            )

        self.assertTrue(Order.objects.filter(pk=order.pk).exists())
        self.assertFalse(ActivityLog.objects.filter(entity_type="order", entity_id=order.pk).exists())
