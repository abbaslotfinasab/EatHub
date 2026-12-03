from django.test import SimpleTestCase, TestCase as DjangoTestCase
from rest_framework import status
from rest_framework.test import APIRequestFactory, force_authenticate
from unittest.mock import patch
from types import SimpleNamespace

from accounts.models import Business, User
from core.enums import PermissionCode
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
from products.presentation.order_delete_views import OrderDeleteAPIView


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


class DeleteOrderUseCaseTests(SimpleTestCase):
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



class OrderDeletePresentationTests(SimpleTestCase):
    def setUp(self):
        self.factory = APIRequestFactory()
        self.view = OrderDeleteAPIView.as_view()
        tenant_patcher = patch(
            "accounts.views.resolve_tenant_context",
            return_value=SimpleNamespace(
                business_id=17,
                role_code="OWNER",
                permissions={PermissionCode.ORDERS_DELETE},
            ),
        )
        tenant_patcher.start()
        self.addCleanup(tenant_patcher.stop)

    def request(self):
        request = self.factory.delete("/api/products/orders/23/delete/")
        request.business_id = 17
        request.permissions = {PermissionCode.ORDERS_DELETE}
        force_authenticate(
            request,
            user=SimpleNamespace(pk=31, is_authenticated=True),
        )
        return request

    @patch("products.presentation.order_delete_views.delete_order", return_value=True)
    def test_success_preserves_http_204_and_scalar_context(self, delete_order):
        response = self.view(self.request(), pk=23)

        self.assertEqual(response.status_code, status.HTTP_204_NO_CONTENT)
        delete_order.assert_called_once_with(
            business_id=17,
            order_id=23,
            actor_id=31,
        )

    @patch("products.presentation.order_delete_views.delete_order", return_value=False)
    def test_missing_or_foreign_tenant_order_remains_404(self, delete_order):
        response = self.view(self.request(), pk=23)

        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    @patch(
        "products.presentation.order_delete_views.delete_order",
        side_effect=OrderDeletionBlocked(INVENTORY_HISTORY_MESSAGE),
    )
    def test_deletion_guard_remains_http_400_with_existing_message(self, delete_order):
        response = self.view(self.request(), pk=23)

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn(INVENTORY_HISTORY_MESSAGE, str(response.data))
