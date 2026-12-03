from inspect import getsource, signature

from django.test import SimpleTestCase

from accounts.views import ExplicitApplicationTenantAPIView
from products.application.create_order import CreateOrder
from products.application.create_order_data import CreateOrderData
from products.presentation.order_create_views import OrderCreateAPIView
from products.urls import urlpatterns


class FakeCreateOrderRepository:
    def __init__(self, result=101):
        self.result = result
        self.calls = []

    def create_order(self, **kwargs):
        self.calls.append(kwargs)
        return self.result


class OrderCreateTenantDtoArchitectureTests(SimpleTestCase):
    def test_order_create_view_uses_application_tenant_base(self):
        self.assertTrue(issubclass(OrderCreateAPIView, ExplicitApplicationTenantAPIView))

    def test_order_create_presentation_uses_scalar_tenant_context(self):
        view_source = getsource(OrderCreateAPIView)
        self.assertIn("request.business_id", view_source)
        self.assertNotRegex(view_source, r"request\\.(business|membership|role)\\b")
        self.assertNotIn("OrderService", view_source)

    def test_application_use_case_depends_only_on_scalar_data_and_port(self):
        parameters = signature(CreateOrder.execute).parameters
        self.assertEqual(set(parameters), {"self", "business_id", "actor_id", "data"})
        self.assertNotIn("Business", getsource(CreateOrder))

    def test_use_case_delegates_scalar_context_to_repository(self):
        repository = FakeCreateOrderRepository()
        data = CreateOrderData(
            idempotency_key="key", customer_id=None, table=None,
            order_type="takeaway", notes=None, items=(),
        )
        result = CreateOrder(repository).execute(
            business_id=42, actor_id=7, data=data,
        )
        self.assertEqual(result, 101)
        self.assertEqual(repository.calls, [{
            "business_id": 42, "actor_id": 7, "data": data,
        }])

    def test_existing_order_create_route_resolves_to_migrated_view(self):
        route_views = {
            pattern.name: getattr(pattern.callback, "cls", None)
            for pattern in urlpatterns
        }
        self.assertIs(route_views["order-create"], OrderCreateAPIView)
