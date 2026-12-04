from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from django.test import SimpleTestCase

from products.application.order_actual_consumption import (
    OrderActualConsumptionInput,
    OrderActualConsumptionLineInput,
    OrderActualConsumptionLineResult,
    OrderActualConsumptionResult,
)
from products.application.record_order_actual_consumption import (
    RecordOrderActualConsumption,
)
from products.infrastructure.django.order_actual_consumption_repository import (
    DjangoOrderActualConsumptionRepository,
)
from products.services.order_inventory_service import OrderInventoryService


class FakeOrderActualConsumptionRepository:
    def __init__(self, result):
        self.result = result
        self.calls = []

    def record(self, data):
        self.calls.append(data)
        return self.result


class OrderActualConsumptionApplicationTests(SimpleTestCase):
    def setUp(self):
        self.data = OrderActualConsumptionInput(
            business_id=42,
            order_id=7,
            actor_id=19,
            idempotency_key=uuid4(),
            lines=(OrderActualConsumptionLineInput(11, "1.25", "kg"),),
        )
        self.result = OrderActualConsumptionResult(
            id=3,
            order_id=7,
            idempotency_key=self.data.idempotency_key,
            created_at=datetime(2026, 12, 4, tzinfo=timezone.utc),
            inventory_operation_id=8,
            lines=(OrderActualConsumptionLineResult(11, 12, 13, "1.25", "kg", 14),),
        )

    def test_use_case_delegates_application_input_to_port(self):
        repository = FakeOrderActualConsumptionRepository(self.result)

        actual = RecordOrderActualConsumption(repository).execute(self.data)

        self.assertEqual(actual, self.result)
        self.assertEqual(repository.calls, [self.data])

    def test_application_use_case_has_no_framework_or_infrastructure_imports(self):
        source = Path(__file__).parent.joinpath(
            "application", "record_order_actual_consumption.py"
        ).read_text(encoding="utf-8")
        self.assertNotRegex(
            source,
            r"(^|\\n)\\s*(from|import) (django|rest_framework|products\\.models|products\\.services|products\\.infrastructure)",
        )

    @patch.object(OrderInventoryService, "record_consumption")
    def test_django_adapter_maps_existing_inventory_event_to_scalar_dto(self, record):
        requirement = SimpleNamespace(
            snapshot=SimpleNamespace(order_item_id=12),
            ingredient_id=13,
        )
        line = SimpleNamespace(
            requirement_id=11,
            requirement=requirement,
            actual_quantity="1.25",
            unit="kg",
            inventory_movement_id=14,
        )
        related = SimpleNamespace(select_related=lambda *args: SimpleNamespace(
            order_by=lambda field: [line]
        ))
        event = SimpleNamespace(
            pk=3,
            order_id=7,
            idempotency_key=self.data.idempotency_key,
            created_at=self.result.created_at,
            inventory_operation_id=8,
            lines=related,
        )
        record.return_value = event

        actual = DjangoOrderActualConsumptionRepository().record(self.data)

        record.assert_called_once_with(
            business_id=42,
            order_id=7,
            actor_id=19,
            idempotency_key=self.data.idempotency_key,
            lines=[{"requirement_id": 11, "quantity": "1.25", "unit": "kg"}],
        )
        self.assertEqual(actual, self.result)
