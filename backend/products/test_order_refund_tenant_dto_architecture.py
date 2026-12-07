from inspect import signature
from pathlib import Path
from unittest.mock import Mock

from django.test import SimpleTestCase

from accounts.views import ExplicitApplicationTenantAPIView
from products.application.create_order_refund import CreateOrderRefund
from products.application.get_order_refund_recovery import GetOrderRefundRecovery
from products.application.order_refund_result import OrderRefundResult
from products.presentation.order_refund_views import OrderRefundAPIView
from products.urls import urlpatterns


class OrderRefundTenantDtoArchitectureTests(SimpleTestCase):
    def test_refund_view_uses_application_tenant_base(self):
        self.assertTrue(
            issubclass(OrderRefundAPIView, ExplicitApplicationTenantAPIView)
        )

    def test_refund_presentation_uses_only_scalar_tenant_context(self):
        source = Path(__file__).parent.joinpath(
            "presentation", "order_refund_views.py"
        ).read_text(encoding="utf-8")
        self.assertNotRegex(source, r"request\.(business|membership|role)\b")
        self.assertIn("request.role_code", source)
        self.assertIn("request.business_id", source)
        self.assertIn("request.user.pk", source)
        self.assertNotIn("OrderService", source)
        self.assertNotIn("CreateOrderRefund", source)

    def test_refund_get_uses_application_recovery_query_not_django_repository(self):
        source = Path(__file__).parent.joinpath(
            "presentation", "order_refund_views.py"
        ).read_text(encoding="utf-8")
        self.assertIn("get_order_refund_recovery(", source)
        self.assertNotIn("DjangoOrderRefundReadRepository", source)
        self.assertNotIn("products.models", source)

    def test_refund_recovery_application_layer_has_no_framework_or_orm_dependencies(self):
        source = Path(__file__).parent.joinpath(
            "application", "get_order_refund_recovery.py"
        ).read_text(encoding="utf-8")
        self.assertNotIn("django", source.lower())
        self.assertNotIn("rest_framework", source)
        self.assertNotIn("products.models", source)
        self.assertNotIn("infrastructure", source)

    def test_recovery_use_case_is_an_application_boundary(self):
        self.assertTrue(callable(GetOrderRefundRecovery.execute))

    def test_existing_refund_route_resolves_to_dto_view(self):
        route_views = {
            pattern.name: getattr(pattern.callback, "cls", None)
            for pattern in urlpatterns
        }
        self.assertIs(route_views["order-refund"], OrderRefundAPIView)

    def test_application_use_case_accepts_only_scalar_actor_and_tenant_ids(self):
        parameters = signature(CreateOrderRefund.execute).parameters
        self.assertIn("business_id", parameters)
        self.assertIn("actor_id", parameters)
        self.assertNotIn("business", parameters)
        self.assertNotIn("user", parameters)

    def test_application_layer_has_no_framework_or_orm_dependencies(self):
        source = Path(__file__).parent.joinpath(
            "application", "create_order_refund.py"
        ).read_text(encoding="utf-8")
        self.assertNotIn("django", source.lower())
        self.assertNotIn("OrderService", source)
        self.assertNotIn("Business.objects", source)

    def test_use_case_delegates_scalar_contract_to_port(self):
        result = OrderRefundResult(
            id=3,
            order_id=7,
            payment_method="customer_account",
            amount=10,
            reason="requested",
            reference="ref",
            created_at=None,
            idempotency_key="key",
        )
        port = Mock()
        port.create_refund.return_value = result

        actual = CreateOrderRefund(port).execute(
            business_id=42,
            order_id=7,
            actor_id=9,
            idempotency_key="key",
            reason="requested",
            reference="ref",
            amount=None,
            confirm_external_refund=False,
        )

        port.create_refund.assert_called_once_with(
            business_id=42,
            order_id=7,
            actor_id=9,
            idempotency_key="key",
            reason="requested",
            reference="ref",
            amount=None,
            confirm_external_refund=False,
        )
        self.assertIs(actual, result)
