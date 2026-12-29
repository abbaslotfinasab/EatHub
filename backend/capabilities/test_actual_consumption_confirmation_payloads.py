from unittest import TestCase

from capabilities.types import CapabilityError
from capabilities.confirmation import _canonical_execution_payload, _operation_summary


class ActualConsumptionConfirmationPayloadTests(TestCase):
    def setUp(self):
        self.payload = {
            "order_id": 91,
            "idempotency_key": "8d2f2f20-1df6-4d2f-95c1-8e0a80f62d33",
            "lines": [
                {"requirement_id": 11, "quantity": "1.250", "unit": "kg"},
                {"requirement_id": 12, "quantity": "0.5"},
            ],
        }

    def test_canonical_payload_and_confirmation_summary_are_minimized(self):
        canonical = _canonical_execution_payload(
            capability_id="orders.record_actual_consumption",
            version="1.0.0",
            payload=self.payload,
        )
        self.assertEqual(canonical, self.payload)
        self.assertEqual(_operation_summary("orders.record_actual_consumption", canonical), {
            "title": "Record actual order consumption",
            "order_id": 91,
            "lines": [
                {"requirement_id": 11, "quantity": "1.250", "unit": "kg"},
                {"requirement_id": 12, "quantity": "0.5"},
            ],
        })

    def test_rejects_authority_fields_duplicate_requirements_and_invalid_quantities(self):
        invalid = (
            {**self.payload, "business_id": 4},
            {**self.payload, "lines": self.payload["lines"] + [self.payload["lines"][0]]},
            {**self.payload, "lines": [{"requirement_id": 11, "quantity": "-1"}]},
            {**self.payload, "lines": [{"requirement_id": 11, "quantity": "1e2"}]},
            {**self.payload, "lines": [{"requirement_id": 11, "quantity": "1.1234567890123"}]},
            {**self.payload, "lines": [{"requirement_id": 11, "quantity": "1", "unit": "ton"}]},
        )
        for payload in invalid:
            with self.subTest(payload=payload), self.assertRaises(CapabilityError):
                _canonical_execution_payload(
                    capability_id="orders.record_actual_consumption",
                    version="1.0.0",
                    payload=payload,
                )

    def test_rejects_unsupported_version(self):
        with self.assertRaises(CapabilityError):
            _canonical_execution_payload(
                capability_id="orders.record_actual_consumption",
                version="2.0.0",
                payload=self.payload,
            )


class ActualConsumptionCompositionTests(TestCase):
    def test_publication_allowlist_is_single_versioned_capability(self):
        from mcp_sdk_spike.restaurant_member_orders_actual_consumption_composition import (
            RESTAURANT_MEMBER_ACTUAL_CONSUMPTION_PUBLICATION_ALLOWLIST,
        )
        self.assertEqual(
            RESTAURANT_MEMBER_ACTUAL_CONSUMPTION_PUBLICATION_ALLOWLIST,
            {"orders.record_actual_consumption": ("orders.record_actual_consumption", "1.0.0")},
        )
