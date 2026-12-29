import hashlib
from types import SimpleNamespace
from unittest.mock import patch

from django.test import SimpleTestCase
from django.utils import timezone

from capabilities.confirmation import _canonical_execution_payload, _operation_summary
from capabilities.models import ConfirmationChallenge
from capabilities.presentation.confirmation_api import _completed_execution_result
from capabilities.schema_validation import JsonSchema202012Validator
from capabilities.types import ActorContext, ActorType, TenantContext, payload_digest
from mcp_sdk_spike.capability_adapter import _PENDING_CONFIRMATION_OUTPUT_SCHEMA


class ActualConsumptionConfirmationContractTests(SimpleTestCase):
    def setUp(self):
        self.payload = {
            "order_id": 41,
            "idempotency_key": "8d2f2f20-1df6-4d2f-95c1-8e0a80f62d33",
            "lines": [{"requirement_id": 11, "quantity": "1.250", "unit": "kg"}],
        }

    def test_pending_confirmation_schema_accepts_actual_consumption_summary(self):
        JsonSchema202012Validator().validate({
            "status": "confirmation_required",
            "capability": "orders.record_actual_consumption",
            "version": "1.0.0",
            "operation": {
                "title": "Record actual order consumption",
                "order_id": 41,
                "lines": [{"requirement_id": 11, "quantity": "1.250", "unit": "kg"}],
            },
            "confirmation_url": "https://eathub.example/confirm/opaque-locator",
            "expires_at": "2026-12-29T10:00:00Z",
        }, _PENDING_CONFIRMATION_OUTPUT_SCHEMA)

    def test_canonical_payload_rejects_unknown_and_duplicate_requirement_fields(self):
        invalid = (
            {**self.payload, "business_id": 9},
            {**self.payload, "lines": self.payload["lines"] * 2},
            {**self.payload, "lines": [{"requirement_id": 11, "quantity": "1e2"}]},
        )
        for payload in invalid:
            with self.subTest(payload=payload), self.assertRaises(Exception):
                _canonical_execution_payload(
                    capability_id="orders.record_actual_consumption",
                    version="1.0.0",
                    payload=payload,
                )
        canonical = _canonical_execution_payload(
            capability_id="orders.record_actual_consumption",
            version="1.0.0",
            payload=self.payload,
        )
        self.assertEqual(_operation_summary("orders.record_actual_consumption", canonical), {
            "title": "Record actual order consumption",
            "order_id": 41,
            "lines": [{"requirement_id": 11, "quantity": "1.250", "unit": "kg"}],
        })


class ActualConsumptionConfirmationReadbackTests(SimpleTestCase):
    def setUp(self):
        self.actor = ActorContext(
            actor_type=ActorType.RESTAURANT_MEMBER,
            actor_id="7",
            permissions=frozenset({"orders.update", "inventory.order.fulfill"}),
        )
        self.tenant = TenantContext(business_id="17")
        self.payload = {
            "order_id": 41,
            "idempotency_key": "8d2f2f20-1df6-4d2f-95c1-8e0a80f62d33",
            "lines": [{"requirement_id": 11, "quantity": "1.250", "unit": "kg"}],
        }
        self.key = self.payload["idempotency_key"]
        self.challenge = SimpleNamespace(
            capability_id="orders.record_actual_consumption",
            capability_version="1.0.0",
            status=ConfirmationChallenge.Status.CONSUMED,
            actor_id="7",
            business_id="17",
            table_session_id=None,
            approved_by_actor_id="7",
            approved_at=timezone.now(),
            consumed_at=timezone.now(),
            execution_payload=self.payload,
            idempotency_key=self.key,
            idempotency_digest=hashlib.sha256(self.key.encode()).hexdigest(),
            input_digest=payload_digest(self.payload),
        )

    @patch("products.models.OrderInventoryConsumption.objects.filter")
    @patch("capabilities.presentation.confirmation_api.IdempotencyRecord.objects.get")
    def test_reads_only_verified_committed_consumption_event(self, record_get, event_filter):
        record_get.return_value = SimpleNamespace(
            completed_at=timezone.now(),
            fingerprint=self.challenge.input_digest,
            result={
                "id": 3, "order_id": 41, "line_count": 1,
                "inventory_operation_id": 8,
            },
        )
        event_filter.return_value.first.return_value = SimpleNamespace(
            lines=SimpleNamespace(count=lambda: 1),
        )
        result = _completed_execution_result(
            challenge=self.challenge, actor=self.actor, tenant=self.tenant,
        )
        self.assertEqual(result, {
            "id": 3, "order_id": 41, "line_count": 1,
            "inventory_operation_id": 8,
        })
        record_get.assert_called_once_with(
            scope="orders.record_actual_consumption@1.0.0:7:17:no-session",
            key=self.key,
        )
        event_filter.assert_called_once_with(
            pk=3, business_id="17", order_id=41, idempotency_key=self.key,
        )

    @patch("capabilities.presentation.confirmation_api.IdempotencyRecord.objects.get")
    def test_malformed_payload_fails_closed_without_reading_idempotency(self, record_get):
        self.challenge.execution_payload = {**self.payload, "business_id": 99}
        result = _completed_execution_result(
            challenge=self.challenge, actor=self.actor, tenant=self.tenant,
        )
        self.assertIsNone(result)
        record_get.assert_not_called()
