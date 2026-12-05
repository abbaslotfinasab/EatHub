from decimal import Decimal

from rest_framework import status
from rest_framework.test import APITestCase

from accounts.models import Business, Membership, Permission, Role, RolePermission, User
from core.enums import PermissionCode
from products.models import Order


class OrderReadApplicationApiRegressionTests(APITestCase):
    def setUp(self):
        self.business = Business.objects.create(name="Order Read API Business")
        self.other_business = Business.objects.create(name="Foreign Order Read API Business")
        self.user = User.objects.create_user(
            email="order-read-application@example.test",
            password="test-password",
            name="Order Read Application User",
        )
        self.role = Role.objects.create(
            business=self.business,
            name="Order Read API Role",
            code="ORDER_READ_API",
        )
        Membership.objects.create(
            user=self.user,
            business=self.business,
            role=self.role,
            is_active=True,
        )
        permission, _ = Permission.objects.get_or_create(
            code=PermissionCode.ORDERS_VIEW.value,
            defaults={"name": PermissionCode.ORDERS_VIEW.label},
        )
        RolePermission.objects.create(role=self.role, permission=permission)
        self.client.force_authenticate(self.user)
        self.client.defaults["HTTP_X_BUSINESS_ID"] = str(self.business.pk)
        self.order = self.create_order(self.business)

    def create_order(self, business):
        return Order.objects.create(
            business=business,
            order_type=Order.OrderType.TAKEAWAY,
            status=Order.Status.PENDING,
            payment_method=Order.PaymentMethod.CASH,
            payment_status=Order.PaymentStatus.PENDING,
            subtotal=Decimal("12.50"),
            total_amount=Decimal("12.50"),
            notes="API contract",
        )

    def test_list_and_detail_preserve_serialized_response_contract(self):
        list_response = self.client.get("/api/products/orders/list/")
        detail_response = self.client.get(f"/api/products/orders/{self.order.pk}/")

        self.assertEqual(list_response.status_code, status.HTTP_200_OK, list_response.data)
        self.assertEqual(detail_response.status_code, status.HTTP_200_OK, detail_response.data)
        self.assertEqual(list_response.data["count"], 1)
        self.assertEqual(list_response.data["results"][0]["id"], self.order.pk)
        self.assertEqual(detail_response.data["id"], self.order.pk)
        self.assertEqual(detail_response.data["notes"], "API contract")
        self.assertEqual(detail_response.data["business"]["id"], self.business.pk)
        self.assertEqual(detail_response.data["items"], [])
        self.assertIsNone(detail_response.data["customer"])
        self.assertIsNone(detail_response.data["customer_balance"])

    def test_detail_hides_orders_from_other_tenants_with_404(self):
        foreign_order = self.create_order(self.other_business)

        response = self.client.get(f"/api/products/orders/{foreign_order.pk}/")

        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)
