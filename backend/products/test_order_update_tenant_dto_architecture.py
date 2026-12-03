from inspect import signature
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from django.test import SimpleTestCase

from accounts.views import ExplicitApplicationTenantAPIView
from products.application.update_order import UpdateOrder
from products.application.update_order_data import UpdateOrderData, UpdateOrderItemData
from products.bootstrap import _build_update_order_data
from products.presentation.order_update_views import OrderUpdateAPIView
from products.urls import urlpatterns


class FakeOrderUpdateRepository:
    def __init__(self):
        self.calls = []

    def update_order(self, **kwargs):
        self.calls.append(kwargs)
        return 73


class OrderUpdateTenantDtoArchitectureTests(SimpleTestCase):
    def test_update_view_uses_application_tenant_base(self):
        self.assertTrue(
            issubclass(OrderUpdateAPIView, ExplicitApplicationTenantAPIView)
        )

    def test_update_presentation_has_no_legacy_tenant_or_service_access(self):
        source = Path(__file__).parent.joinpath(
            "presentation", "order_update_views.py"
        ).read_text(encoding="utf-8")
        self.assertNotRegex(source, r"request\.(business|membership|role)\b")
        self.assertNotIn("OrderService", source)
        self.assertNotIn("products.models", source)
        self.assertIn("request.role_code", source)
        self.assertIn("request.business_id", source)
        self.assertIn("actor_id=request.user.pk", source)

    def test_existing_update_route_resolves_to_dto_view(self):
        route_views = {
            pattern.name: getattr(pattern.callback, "cls", None)
            for pattern in urlpatterns
        }
        self.assertIs(route_views["order-update"], OrderUpdateAPIView)

    def test_use_case_accepts_only_scalar_context_and_data_dto(self):
        parameters = signature(UpdateOrder.execute).parameters
        self.assertEqual(
            set(parameters),
            {"self", "business_id", "order_id", "actor_id", "data"},
        )
        self.assertNotIn("business", parameters)
        self.assertNotIn("user", parameters)
        self.assertNotIn("validated_data", parameters)

    def test_use_case_delegates_to_port_and_returns_scalar_order_id(self):
        repository = FakeOrderUpdateRepository()
        data = UpdateOrderData(changes=(("notes", "updated"),))

        result = UpdateOrder(repository).execute(
            business_id=42,
            order_id=7,
            actor_id=9,
            data=data,
        )

        self.assertEqual(result, 73)
        self.assertEqual(
            repository.calls,
            [{
                "business_id": 42,
                "order_id": 7,
                "actor_id": 9,
                "data": data,
            }],
        )

    def test_input_dto_converts_customer_and_items_to_scalar_values(self):
        customer = SimpleNamespace(pk=11)
        data = _build_update_order_data({
            "customer": customer,
            "notes": "updated",
            "items": [
                {"menu_item_id": 5, "quantity": 2, "notes": "no onion"},
            ],
        })

        self.assertEqual(
            data.changes,
            (
                ("customer", 11),
                ("notes", "updated"),
                ("items", (UpdateOrderItemData(5, 2, "no onion"),)),
            ),
        )
        self.assertFalse(any(hasattr(value, "_meta") for _, value in data.changes))

    def test_input_dto_preserves_explicit_null_customer_and_empty_items(self):
        data = UpdateOrderData.from_validated_data({
            "customer": None,
            "items": [],
        })
        self.assertEqual(data.changes, (("customer", None), ("items", ())))
