import hashlib
from types import SimpleNamespace
from unittest.mock import patch

from django.test import SimpleTestCase
from django.utils import timezone

from capabilities.confirmation import _canonical_execution_payload, _operation_summary
from capabilities.models import ConfirmationChallenge
from capabilities.schema_validation import JsonSchema202012Validator
from mcp_sdk_spike.capability_adapter import _PENDING_CONFIRMATION_OUTPUT_SCHEMA
from capabilities.presentation.confirmation_api import _completed_execution_result
from capabilities.types import ActorContext, ActorType, CapabilityError, TenantContext, payload_digest


class OrderUpdateConfirmationPayloadTests(SimpleTestCase):
    def test_canonicalizes_only_permitted_order_fields(self):
        payload = {
            "order_id": 41,
            "table": None,
            "order_type": "takeaway",
            "notes": "Pickup at side door",
        }
        canonical = _canonical_execution_payload(
            capability_id="orders.update",
            version="1.0.0",
            payload=payload,
        )
        self.assertEqual(canonical, payload)
        self.assertEqual(_operation_summary("orders.update", canonical), {
            "title": "Update restaurant order",
            "order_id": 41,
            "changes": {
                "table": None,
                "order_type": "takeaway",
                "notes": "Pickup at side door",
            },
        })

    def test_pending_confirmation_schema_accepts_order_update_summary(self):
        JsonSchema202012Validator().validate({
            "status": "confirmation_required",
            "capability": "orders.update",
            "version": "1.0.0",
            "operation": {
                "title": "Update restaurant order",
                "order_id": 41,
                "changes": {"table": None, "order_type": "takeaway", "notes": "Updated"},
            },
            "confirmation_url": "https://eathub.example/confirm/opaque-locator",
            "expires_at": "2026-12-29T10:00:00Z",
        }, _PENDING_CONFIRMATION_OUTPUT_SCHEMA)

        with self.assertRaises(CapabilityError):
            JsonSchema202012Validator().validate({
                "status": "confirmation_required",
                "capability": "orders.update",
                "version": "1.0.0",
                "operation": {
                    "title": "Invalid mixed summary",
                    "order_id": 41,
                    "changes": {"payment_status": "paid"},
                },
                "confirmation_url": "https://eathub.example/confirm/opaque-locator",
                "expires_at": "2026-12-29T10:00:00Z",
            }, _PENDING_CONFIRMATION_OUTPUT_SCHEMA)

    def test_rejects_empty_unknown_and_malformed_order_update_payloads(self):
        invalid_payloads = (
            {"order_id": 41},
            {"order_id": 41, "payment_status": "paid"},
            {"order_id": True, "notes": "Invalid id"},
            {"order_id": 41, "table": 0},
            {"order_id": 41, "order_type": "unknown"},
            {"order_id": 41, "order_type": []},
            {"order_id": 41, "notes": 12},
            {"order_id": 41, "notes": "x" * 2001},
        )
        for payload in invalid_payloads:
            with self.subTest(payload=payload), self.assertRaises(CapabilityError):
                _canonical_execution_payload(
                    capability_id="orders.update",
                    version="1.0.0",
                    payload=payload,
                )


class OrderUpdateConfirmationReadbackTests(SimpleTestCase):
    def setUp(self):
        self.actor = ActorContext(
            actor_type=ActorType.RESTAURANT_MEMBER,
            actor_id="7",
            permissions=frozenset({"orders.update"}),
        )
        self.tenant = TenantContext(business_id="17")
        self.payload = {"order_id": 41, "notes": "Updated"}
        self.key = "server-generated-order-update-key"
        self.challenge = SimpleNamespace(
            capability_id="orders.update",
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
            idempotency_digest=hashlib.sha256(self.key.encode("utf-8")).hexdigest(),
            input_digest=payload_digest(self.payload),
        )

    @patch("products.models.Order.objects.filter")
    @patch("capabilities.presentation.confirmation_api.IdempotencyRecord.objects.get")
    def test_reads_only_verified_committed_order_update(self, record_get, order_filter):
        record_get.return_value = SimpleNamespace(
            completed_at=timezone.now(),
            fingerprint=self.challenge.input_digest,
            result={"id": 41, "updated": True},
        )
        order_filter.return_value.exists.return_value = True

        result = _completed_execution_result(
            challenge=self.challenge,
            actor=self.actor,
            tenant=self.tenant,
        )

        self.assertEqual(result, {"id": 41, "updated": True})
        record_get.assert_called_once_with(
            scope="orders.update@1.0.0:7:17:no-session",
            key=self.key,
        )
        order_filter.assert_called_once_with(pk=41, business_id="17")

    @patch("capabilities.presentation.confirmation_api.IdempotencyRecord.objects.get")
    def test_malformed_or_noncanonical_payload_fails_closed(self, record_get):
        self.challenge.execution_payload = {
            "order_id": 41,
            "notes": "Updated",
            "payment_status": "paid",
        }
        result = _completed_execution_result(
            challenge=self.challenge,
            actor=self.actor,
            tenant=self.tenant,
        )
        self.assertIsNone(result)
        record_get.assert_not_called()

    @patch("capabilities.presentation.confirmation_api.IdempotencyRecord.objects.get")
    def test_mismatched_idempotency_result_fails_closed(self, record_get):
        record_get.return_value = SimpleNamespace(
            completed_at=timezone.now(),
            fingerprint=self.challenge.input_digest,
            result={"id": 42, "updated": True},
        )
        result = _completed_execution_result(
            challenge=self.challenge,
            actor=self.actor,
            tenant=self.tenant,
        )
        self.assertIsNone(result)
