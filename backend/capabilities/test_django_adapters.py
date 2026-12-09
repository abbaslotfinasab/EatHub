from concurrent.futures import ThreadPoolExecutor
from threading import Event, Thread

from django.core.exceptions import ValidationError
from django.db import connection, close_old_connections
from django.test import TestCase, TransactionTestCase
from django.utils import timezone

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
            occurred_at=timezone.now(),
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


class DjangoIdempotencyConcurrencyTests(TransactionTestCase):
    reset_sequences = True

    def test_concurrent_same_key_executes_operation_once_on_postgresql(self):
        if connection.vendor != "postgresql":
            self.skipTest("This concurrency guarantee is validated on PostgreSQL.")
        entered_operation = Event()
        release_operation = Event()
        second_started = Event()
        operation_calls = []
        results = []
        errors = []

        def operation():
            operation_calls.append("called")
            entered_operation.set()
            if not release_operation.wait(timeout=10):
                raise RuntimeError("test synchronization timed out")
            return {"created": True}

        def invoke(is_second=False):
            close_old_connections()
            try:
                if is_second:
                    second_started.set()
                result = DjangoIdempotencyStore().execute_once(
                    scope="scope:tenant:42:session:9",
                    key="same-key",
                    fingerprint="d" * 64,
                    operation=operation,
                )
                results.append(result)
            except Exception as exc:
                errors.append(exc)
            finally:
                close_old_connections()

        first = Thread(target=invoke)
        first.start()
        self.assertTrue(entered_operation.wait(timeout=10))

        second = Thread(target=invoke, kwargs={"is_second": True})
        second.start()
        self.assertTrue(second_started.wait(timeout=10))
        release_operation.set()

        first.join(timeout=15)
        second.join(timeout=15)
        self.assertFalse(first.is_alive())
        self.assertFalse(second.is_alive())
        self.assertEqual(errors, [])
        self.assertEqual(operation_calls, ["called"])
        self.assertEqual(results, [{"created": True}, {"created": True}])
        self.assertEqual(IdempotencyRecord.objects.count(), 1)
