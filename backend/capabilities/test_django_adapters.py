from threading import Event, Thread

from django.core.exceptions import ValidationError
from django.db import IntegrityError, connection, close_old_connections, transaction
from django.test import TestCase, TransactionTestCase
from django.utils import timezone

from capabilities.django_adapters import DjangoAtomicUnitOfWork, DjangoAuditSink, DjangoIdempotencyStore
from capabilities.dispatcher import CapabilityDispatcher
from capabilities.policy import CapabilityPolicy
from capabilities.registry import CapabilityDefinition, CapabilityRegistry
from capabilities.schema_validation import JsonSchema202012Validator
from capabilities.models import AuditEvent, IdempotencyRecord
from capabilities.ports import InvocationAuditEvent
from capabilities.types import (ActorContext, ActorType, Availability, CapabilityError, Effect, ExecutionContext, IdempotencyMode, Risk, TenantContext, TenantMode)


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


    def test_completed_result_lookup_does_not_create_or_execute(self):
        self.assertIsNone(self.idempotency.get_completed_result(
            scope="scope", key="missing", fingerprint="a" * 64,
        ))
        calls = []
        self.idempotency.execute_once(
            scope="scope", key="key", fingerprint="b" * 64,
            operation=lambda: calls.append("called") or {"order_id": 42},
        )
        result = self.idempotency.get_completed_result(
            scope="scope", key="key", fingerprint="b" * 64,
        )
        self.assertEqual(result, {"order_id": 42})
        self.assertEqual(calls, ["called"])
        self.assertEqual(IdempotencyRecord.objects.count(), 1)

    def test_completed_result_lookup_rejects_key_fingerprint_conflict(self):
        self.idempotency.execute_once(
            scope="scope", key="key", fingerprint="c" * 64,
            operation=lambda: {"ok": True},
        )
        with self.assertRaises(CapabilityError) as raised:
            self.idempotency.get_completed_result(
                scope="scope", key="key", fingerprint="d" * 64,
            )
        self.assertEqual(raised.exception.code, "IDEMPOTENCY_CONFLICT")

    def test_completed_result_lookup_rejects_incomplete_record(self):
        IdempotencyRecord.objects.create(
            scope="scope", key="incomplete", fingerprint="e" * 64,
        )
        with self.assertRaises(CapabilityError) as raised:
            self.idempotency.get_completed_result(
                scope="scope", key="incomplete", fingerprint="e" * 64,
            )
        self.assertEqual(raised.exception.code, "IDEMPOTENCY_STATE_INVALID")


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



class AtomicDispatchAuditTests(TestCase):
    def test_success_audit_failure_rolls_back_domain_and_idempotency_rows(self):
        class FailSuccessAuditSink:
            def __init__(self):
                self.delegate = DjangoAuditSink()

            def record(self, event):
                if event.outcome == "success":
                    raise RuntimeError("simulated audit persistence failure")
                self.delegate.record(event)

        registry = CapabilityRegistry()

        def handler(_data, _context):
            # Stand-in for a domain write performed by the capability handler.
            IdempotencyRecord.objects.create(
                scope="domain-write", key="created", fingerprint="e" * 64,
            )
            return {"ok": True}

        registry.register(CapabilityDefinition(
            capability_id="test.atomic_write",
            version="1.0.0",
            summary="Atomic test write",
            description="Exercises audit/idempotency transaction coupling.",
            input_schema={"type": "object", "additionalProperties": False},
            output_schema={
                "type": "object",
                "required": ["ok"],
                "properties": {"ok": {"type": "boolean"}},
                "additionalProperties": False,
            },
            handler=handler,
            allowed_actor_types=frozenset({ActorType.CUSTOMER}),
            tenant_mode=TenantMode.PUBLIC,
            effect=Effect.WRITE,
            idempotency=IdempotencyMode.REQUIRED,
            risk=Risk.LOW,
            allowed_disclosure_purposes=frozenset({"test"}),
            availability=Availability.IMPLEMENTED,
        ))

        class RateLimiter:
            def check(self, **_kwargs):
                return None

        dispatcher = CapabilityDispatcher(
            registry=registry,
            validator=JsonSchema202012Validator(),
            policy=CapabilityPolicy(),
            audit_sink=FailSuccessAuditSink(),
            rate_limiter=RateLimiter(),
            idempotency_store=DjangoIdempotencyStore(),
            atomic_unit_of_work=DjangoAtomicUnitOfWork(),
        )
        context = ExecutionContext(
            actor=ActorContext(ActorType.CUSTOMER, actor_id="customer-1"),
            tenant=TenantContext(),
            channel="test",
            disclosure_purpose="test",
            request_id="atomic-request",
            correlation_id="atomic-correlation",
            idempotency_key="atomic-key",
        )

        with self.assertRaises(CapabilityError) as raised:
            dispatcher.invoke(
                capability_id="test.atomic_write",
                version="1.0.0",
                input_data={},
                context=context,
            )

        self.assertEqual(raised.exception.code, "INTERNAL_ERROR")
        self.assertFalse(IdempotencyRecord.objects.filter(scope="domain-write").exists())
        self.assertFalse(
            IdempotencyRecord.objects.filter(scope__contains="test.atomic_write").exists()
        )
        self.assertEqual(
            AuditEvent.objects.filter(
                correlation_id="atomic-correlation", outcome="failed"
            ).count(),
            1,
        )



class PostgreSQLAuditAppendOnlyTests(TransactionTestCase):
    def setUp(self):
        if connection.vendor != "postgresql":
            self.skipTest("Database-level audit immutability is enforced by PostgreSQL triggers.")
        DjangoAuditSink().record(InvocationAuditEvent(
            capability_id="menu.search_items",
            version="1.0.0",
            actor_type="anonymous_customer",
            actor_id=None,
            business_id="42",
            channel="mcp",
            request_id="append-only-request",
            correlation_id="append-only-correlation",
            outcome="success",
            occurred_at=timezone.now(),
        ))

    def test_raw_sql_update_is_rejected_by_database_trigger(self):
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                with connection.cursor() as cursor:
                    cursor.execute(
                        "UPDATE capability_audit_event SET outcome = 'failed' "
                        "WHERE correlation_id = %s",
                        ["append-only-correlation"],
                    )

    def test_raw_sql_delete_is_rejected_by_database_trigger(self):
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                with connection.cursor() as cursor:
                    cursor.execute(
                        "DELETE FROM capability_audit_event WHERE correlation_id = %s",
                        ["append-only-correlation"],
                    )

