from decimal import Decimal
from uuid import uuid4

from rest_framework import status
from rest_framework.test import APITestCase

from accounts.models import Business, Membership, Permission, Role, RolePermission, User
from core.enums import PermissionCode
from products.models import Menu, MenuItem, Order


class CreateOrderApiRegressionTests(APITestCase):
    def setUp(self):
        self.business = Business.objects.create(name="Create Order API Business", default_currency="GBP")
        self.user = User.objects.create_user(
            email="create-order-api@example.test",
            password="test-password",
            name="Create Order API User",
        )
        self.role = Role.objects.create(
            business=self.business,
            name="Order Creator",
            code="ORDER_CREATOR",
        )
        Membership.objects.create(
            user=self.user, business=self.business, role=self.role, is_active=True
        )
        permission, _ = Permission.objects.get_or_create(
            code=PermissionCode.ORDERS_CREATE.value,
            defaults={"name": PermissionCode.ORDERS_CREATE.label},
        )
        RolePermission.objects.create(role=self.role, permission=permission)
        self.client.force_authenticate(self.user)
        self.client.defaults["HTTP_X_BUSINESS_ID"] = str(self.business.pk)
        self.menu = Menu.objects.create(
            business=self.business, name="API Menu", category="Test", is_active=True
        )
        self.menu_item = MenuItem.objects.create(
            business=self.business, menu=self.menu, name="API Dish",
            price=Decimal("8.25"), is_available=True,
        )

    def test_create_order_keeps_http_201_and_serialized_response_contract(self):
        response = self.client.post(
            "/api/products/orders/",
            {
                "idempotency_key": str(uuid4()),
                "order_type": Order.OrderType.TAKEAWAY,
                "table": 3,
                "notes": "No salt",
                "items": [
                    {
                        "menu_item_id": self.menu_item.pk,
                        "quantity": 2,
                        "notes": "Warm",
                    }
                ],
            },
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_201_CREATED, response.data)
        order = Order.objects.get(pk=response.data["id"])
        self.assertEqual(order.business_id, self.business.pk)
        self.assertEqual(response.data["order_type"], Order.OrderType.TAKEAWAY)
        self.assertEqual(response.data["items"][0]["menu_item_name"], "API Dish")
        self.assertEqual(Decimal(response.data["subtotal"]), Decimal("16.50"))
        self.assertEqual(Decimal(response.data["total_amount"]), Decimal("16.50"))
