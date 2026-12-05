from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from django.test import SimpleTestCase

from products.application.get_order_actual_consumption import GetOrderActualConsumption
from products.application.order_actual_consumption_read import (
    OrderActualConsumptionReadResult,
    OrderActualConsumptionRequirementRead,
)
from products.infrastructure.django.order_actual_consumption_read_repository import (
    DjangoOrderActualConsumptionReadRepository,
)
from products.models import Order, OrderInventoryConsumptionLine, OrderItemIngredientRequirement


class FakeOrderActualConsumptionReadRepository:
    def __init__(self, result):
        self.result = result
        self.calls = []

    def get_for_order(self, business_id, order_id):
        self.calls.append((business_id, order_id))
        return self.result


class GetOrderActualConsumptionApplicationTests(SimpleTestCase):
    def test_query_delegates_tenant_scope_to_repository(self):
        result = OrderActualConsumptionReadResult(order_id=7, requirements=())
        repository = FakeOrderActualConsumptionReadRepository(result)

        actual = GetOrderActualConsumption(repository).execute(
            business_id=42,
            order_id=7,
        )

        self.assertEqual(actual, result)
        self.assertEqual(repository.calls, [(42, 7)])

    def test_application_query_has_no_framework_or_infrastructure_imports(self):
        source = Path(__file__).parent.joinpath(
            "application", "get_order_actual_consumption.py"
        ).read_text(encoding="utf-8")
        self.assertNotRegex(
            source,
            r"(^|\\n)\\s*(from|import) (django|rest_framework|products\\.models|products\\.services|products\\.infrastructure)",
        )


class DjangoOrderActualConsumptionReadRepositoryTests(SimpleTestCase):
    @patch("products.infrastructure.django.order_actual_consumption_read_repository.OrderInventoryService.resolve_requirement_ingredients")
    def test_maps_tenant_scoped_requirements_and_actual_totals(self, resolve_ingredients):
        order = SimpleNamespace(pk=7)
        order_query = SimpleNamespace(only=lambda *fields: SimpleNamespace(first=lambda: order))
        requirement = SimpleNamespace(
            pk=11,
            snapshot=SimpleNamespace(
                order_item_id=12,
                order_item=SimpleNamespace(menu_item_name="Soup"),
            ),
            ingredient_id=13,
            standard_quantity=Decimal("2.500"),
            unit="kg",
        )
        requirement_query = SimpleNamespace(
            select_related=lambda *fields: SimpleNamespace(
                order_by=lambda *fields: [requirement]
            )
        )
        aggregate_query = SimpleNamespace(
            values=lambda *fields: SimpleNamespace(
                annotate=lambda **kwargs: [
                    {"requirement_id": 11, "total": Decimal("1.250")}
                ]
            )
        )
        order_manager = SimpleNamespace(filter=Mock(return_value=order_query))
        requirement_manager = SimpleNamespace(filter=Mock(return_value=requirement_query))
        consumption_manager = SimpleNamespace(filter=Mock(return_value=aggregate_query))
        with (
            patch.object(Order, "objects", order_manager),
            patch.object(OrderItemIngredientRequirement, "objects", requirement_manager),
            patch.object(OrderInventoryConsumptionLine, "objects", consumption_manager),
        ):
            resolve_ingredients.return_value = [SimpleNamespace(id=13, name="Flour")]

            result = DjangoOrderActualConsumptionReadRepository().get_for_order(42, 7)

        order_manager.filter.assert_called_once_with(business_id=42, pk=7)
        requirement_manager.filter.assert_called_once_with(
            snapshot__business_id=42,
            snapshot__order_id=7,
            snapshot__order__business_id=42,
        )
        consumption_manager.filter.assert_called_once_with(
            consumption__business_id=42,
            consumption__order_id=7,
            requirement_id__in=[11],
        )
        resolve_ingredients.assert_called_once_with(business_id=42, ingredient_ids=[13])
        self.assertEqual(result, OrderActualConsumptionReadResult(
            order_id=7,
            requirements=(OrderActualConsumptionRequirementRead(
                requirement_id=11,
                order_item_id=12,
                menu_item_name="Soup",
                ingredient_id=13,
                ingredient_name="Flour",
                standard_quantity="2.500",
                actual_quantity="1.250",
                unit="kg",
                has_actual_record=True,
            ),),
        ))

    def test_missing_order_returns_none_without_querying_requirements(self):
        order_query = SimpleNamespace(only=lambda *fields: SimpleNamespace(first=lambda: None))
        order_manager = SimpleNamespace(filter=Mock(return_value=order_query))
        with patch.object(Order, "objects", order_manager):
            result = DjangoOrderActualConsumptionReadRepository().get_for_order(42, 7)
        self.assertIsNone(result)
        order_manager.filter.assert_called_once_with(business_id=42, pk=7)

    def test_empty_requirements_returns_empty_result_without_resolving_ingredients(self):
        order = SimpleNamespace(pk=7)
        order_query = SimpleNamespace(only=lambda *fields: SimpleNamespace(first=lambda: order))
        requirement_query = SimpleNamespace(
            select_related=lambda *fields: SimpleNamespace(order_by=lambda *fields: [])
        )
        order_manager = SimpleNamespace(filter=Mock(return_value=order_query))
        requirement_manager = SimpleNamespace(filter=Mock(return_value=requirement_query))
        with (
            patch.object(Order, "objects", order_manager),
            patch.object(OrderItemIngredientRequirement, "objects", requirement_manager),
            patch("products.infrastructure.django.order_actual_consumption_read_repository.OrderInventoryService.resolve_requirement_ingredients") as resolve,
        ):
            result = DjangoOrderActualConsumptionReadRepository().get_for_order(42, 7)
        self.assertEqual(result, OrderActualConsumptionReadResult(order_id=7, requirements=()))
        resolve.assert_not_called()
