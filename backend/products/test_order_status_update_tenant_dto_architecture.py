from inspect import signature
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from django.test import SimpleTestCase

from accounts.views import ExplicitApplicationTenantAPIView
from products.application.order_status_update_result import OrderStatusUpdateResult
from products.application.update_order_status import UpdateOrderStatus
from products.infrastructure.django.order_status_update_repository import (
    DjangoOrderStatusUpdateRepository,
)
from products.presentation.order_status_update_views import OrderStatusUpdateAPIView
from products.services.order_service import OrderService
from products.urls import urlpatterns


class FakeOrderStatusUpdateRepository:
    def __init__(self, result=None):
        self.result = result
        self.calls = []

    def update_status(self, **kwargs):
        self.calls.append(kwargs)
        return self.result


class OrderStatusUpdateTenantDtoArchitectureTests(SimpleTestCase):
    def test_status_update_view_uses_application_tenant_base(self):
        self.assertTrue(
            issubclass(OrderStatusUpdateAPIView, ExplicitApplicationTenantAPIView)
        )

    def test_status_update_presentation_has_no_legacy_tenant_model_access(self):
        source = Path(__file__).parent.joinpath(
            "presentation", "order_status_update_views.py"
        ).read_text(encoding="utf-8")
        self.assertNotRegex(source, r"request\.(business|membership|role)\b")
        self.assertIn("request.role_code", source)
        self.assertIn("request.business_id", source)
        self.assertIn("from products.bootstrap import update_order_status", source)
        self.assertNotIn("products.infrastructure", source)

    def test_existing_status_update_route_resolves_to_dto_view(self):
        route_views = {
            pattern.name: getattr(pattern.callback, "cls", None)
            for pattern in urlpatterns
        }
        self.assertIs(route_views["order-status-update"], OrderStatusUpdateAPIView)

    def test_use_case_accepts_only_scalar_tenant_and_actor_ids(self):
        parameters = signature(UpdateOrderStatus.execute).parameters
        self.assertIn("business_id", parameters)
        self.assertIn("actor_id", parameters)
        self.assertNotIn("business", parameters)
        self.assertNotIn("user", parameters)

    def test_application_use_case_has_no_framework_or_infrastructure_imports(self):
        source = Path(__file__).parent.joinpath(
            "application", "update_order_status.py"
        ).read_text(encoding="utf-8")
        self.assertNotRegex(
            source,
            r"(^|\n)\s*(from|import) (django|rest_framework|accounts\.models|products\.models|products\.services|products\.infrastructure)",
        )

    def test_use_case_delegates_scalar_contract_to_repository(self):
        result = OrderStatusUpdateResult(
            order_id=7,
            status="confirmed",
            payment_status="pending",
            payment_method="cash",
        )
        repository = FakeOrderStatusUpdateRepository(result=result)

        actual = UpdateOrderStatus(repository).execute(
            business_id=42,
            order_id=7,
            actor_id=19,
            status="confirmed",
            payment_status=None,
            payment_method="cash",
        )

        self.assertEqual(actual, result)
        self.assertEqual(
            repository.calls,
            [{
                "business_id": 42,
                "order_id": 7,
                "actor_id": 19,
                "status": "confirmed",
                "payment_status": None,
                "payment_method": "cash",
            }],
        )

    @patch.object(OrderService, "update_status")
    @patch("products.infrastructure.django.order_status_update_repository.Business.objects.get")
    @patch("products.infrastructure.django.order_status_update_repository.get_user_model")
    def test_django_adapter_resolves_models_and_returns_scalar_result(
        self, get_user_model, get_business, update_status
    ):
        business = object()
        actor = object()
        user_manager = get_user_model.return_value
        user_manager.objects.get.return_value = actor
        get_business.return_value = business
        update_status.return_value = SimpleNamespace(
            pk=7,
            status="confirmed",
            payment_status="pending",
            payment_method="cash",
        )

        result = DjangoOrderStatusUpdateRepository().update_status(
            business_id=42,
            order_id=7,
            actor_id=19,
            status="confirmed",
        )

        get_business.assert_called_once_with(pk=42)
        user_manager.objects.get.assert_called_once_with(pk=19)
        update_status.assert_called_once_with(
            business=business,
            order_id=7,
            status="confirmed",
            payment_status=None,
            payment_method=None,
            user=actor,
        )
        self.assertEqual(
            result,
            OrderStatusUpdateResult(
                order_id=7,
                status="confirmed",
                payment_status="pending",
                payment_method="cash",
            ),
        )
