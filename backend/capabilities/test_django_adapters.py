from django.core.exceptions import ValidationError
from django.test import TestCase

from capabilities.django_adapters import DjangoAuditSink, DjangoIdempotencyStore
from capabilities.models import AuditEvent, IdempotencyRecord
from capabilities.ports import InvocationAuditEvent
from capabilities.types import CapabilityError


class DjangoCapabilityAdapterTests(TestCase):
    def setUp(self):
        self.audit = DjangoAuditSink()
        self.idempotency = DjangoIdempotencyStore()
        self.event = InvocationAuditEvent(
            capability_id="menu.search_items",
            version="1.0.0",
            actor_type="anonymous_customer",
            actor_id=None,
            business_id="42",
            channel="mcp",
            request_id="req-1",
            correlation_id="corr-1",
            outcome="success",
            occurred_at=__import__("django.utils.timezone", fromlist=["now"]).now(),
        )

    def test_audit_event_is_persisted_with_tenant_and_correlation_snapshots(self):
        self.audit.record(self.event)
        saved = AuditEvent.objects.get(correlation_id="corr-1")
        self.assertEqual(saved.business_id, "42")
        self.assertEqual(saved.actor_type, "anonymous_customer")
        self.assertEqual(saved.outcome, "success")

    def test_audit_event_rejects_instance_mutation_and_deletion(self):
        self.audit.record(self.event)
        saved = AuditEvent.objects.get(correlation_id="corr-1")
        saved.outcome = "failed"
        with self.assertRaises(ValidationError):
            saved.save()
        with self.assertRaises(ValidationError):
            saved.delete()
        with self.assertRaises(ValidationError):
            AuditEvent.objects.filter(pk=saved.pk).update(outcome="failed")
        with self.assertRaises(ValidationError):
            AuditEvent.objects.filter(pk=saved.pk).delete()

    def test_idempotency_executes_once_and_replays_stored_json(self):
        calls = []
        operation = lambda: calls.append("called") or {"order_id": 123}
        first = self.idempotency.execute_once(
            scope="menu.search_items:business:42:session:7",
            key="request-1",
            fingerprint="a" * 64,
            operation=operation,
        )
        second = self.idempotency.execute_once(
            scope="menu.search_items:business:42:session:7",
            key="request-1",
            fingerprint="a" * 64,
            operation=operation,
        )
        self.assertEqual(first, {"order_id": 123})
        self.assertEqual(second, first)
        self.assertEqual(calls, ["called"])
        self.assertEqual(IdempotencyRecord.objects.count(), 1)

    def test_idempotency_key_conflict_does_not_execute_operation(self):
        self.idempotency.execute_once(
            scope="scope",
            key="key",
            fingerprint="a" * 64,
            operation=lambda: {"ok": True},
        )
        calls = []
        with self.assertRaises(CapabilityError) as raised:
            self.idempotency.execute_once(
                scope="scope",
                key="key",
                fingerprint="b" * 64,
                operation=lambda: calls.append("called") or {"ok": False},
            )
        self.assertEqual(raised.exception.code, "IDEMPOTENCY_CONFLICT")
        self.assertEqual(calls, [])

    def test_failed_operation_rolls_back_incomplete_idempotency_record(self):
        def fail():
            raise RuntimeError("handler failed")

        with self.assertRaises(RuntimeError):
            self.idempotency.execute_once(
                scope="scope",
                key="failed",
                fingerprint="c" * 64,
                operation=fail,
            )
        self.assertFalse(IdempotencyRecord.objects.filter(scope="scope", key="failed").exists())
