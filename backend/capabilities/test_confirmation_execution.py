from threading import Event, Thread

from django.db import close_old_connections, connection, transaction
from django.test import TestCase, TransactionTestCase

from capabilities.confirmation import ConfirmationEvidenceService
from capabilities.confirmation_execution import DjangoConfirmationExecutor
from capabilities.dispatcher import CapabilityDispatcher
from capabilities.django_adapters import DjangoAtomicUnitOfWork, DjangoAuditSink, DjangoIdempotencyStore
from capabilities.models import AuditEvent, ConfirmationChallenge, IdempotencyRecord
from capabilities.policy import CapabilityPolicy
from capabilities.registry import CapabilityDefinition, CapabilityRegistry
from capabilities.schema_validation import JsonSchema202012Validator
from capabilities.types import (
    ActorContext,
    ActorType,
    Availability,
    CapabilityError,
    ConfirmationMode,
    Effect,
    ExecutionContext,
    IdempotencyMode,
    Risk,
    TenantContext,
    TenantMode,
    payload_digest,
)


class AllowRateLimit:
    def check(self, **_kwargs):
        return None


class ConfirmationExecutionFixture:
    def build_runtime(self):
        self.evidence = ConfirmationEvidenceService()
        self.executor = DjangoConfirmationExecutor(evidence_service=self.evidence)
        self.audit = DjangoAuditSink()
        self.idempotency = DjangoIdempotencyStore()
        self.handler_calls = []
        self.fail_handler = False
        self.handler_entered = None
        self.handler_release = None
        self.registry = CapabilityRegistry()

        def handler(data, _context):
            self.handler_calls.append(dict(data))
            IdempotencyRecord.objects.create(
                scope="domain-order-write",
                key="order-42",
                fingerprint="f" * 64,
                result={"status": data["status"]},
            )
            if self.handler_entered is not None:
                self.handler_entered.set()
                if not self.handler_release.wait(timeout=15):
                    raise RuntimeError("concurrency test synchronization timed out")
            if self.fail_handler:
                raise RuntimeError("simulated domain write failure")
            return {"status": data["status"]}

        self.registry.register(CapabilityDefinition(
            capability_id="orders.update_status",
            version="1.0.0",
            summary="Update an order status",
            description="Applies one authorized restaurant order status transition.",
            input_schema={
                "type": "object",
                "required": ["order_id", "status"],
                "properties": {
                    "order_id": {"type": "integer", "minimum": 1},
                    "status": {"type": "string", "enum": ["ready", "cancelled"]},
                },
                "additionalProperties": False,
            },
            output_schema={
                "type": "object",
                "required": ["status"],
                "properties": {"status": {"type": "string"}},
                "additionalProperties": False,
            },
            handler=handler,
            allowed_actor_types=frozenset({ActorType.RESTAURANT_MEMBER}),
            tenant_mode=TenantMode.REQUIRED,
            effect=Effect.WRITE,
            risk=Risk.HIGH,
            required_scopes=frozenset({"orders.update"}),
            confirmation=ConfirmationMode.EXPLICIT_USER,
            idempotency=IdempotencyMode.REQUIRED,
            allowed_disclosure_purposes=frozenset({"restaurant_operations"}),
            availability=Availability.IMPLEMENTED,
        ))
        self.dispatcher = CapabilityDispatcher(
            registry=self.registry,
            validator=JsonSchema202012Validator(),
            policy=CapabilityPolicy(),
            audit_sink=self.audit,
            rate_limiter=AllowRateLimit(),
            idempotency_store=self.idempotency,
            atomic_unit_of_work=DjangoAtomicUnitOfWork(),
        )
        self.actor = ActorContext(
            ActorType.RESTAURANT_MEMBER,
            actor_id="user-17",
            permissions=frozenset({"orders.update"}),
        )
        self.tenant = TenantContext(business_id="business-9")
        self.input_data = {"order_id": 42, "status": "ready"}
        self.locator, self.challenge = self.evidence.issue(
            capability_id="orders.update_status",
            version="1.0.0",
            input_digest=payload_digest(self.input_data),
            execution_payload=self.input_data,
            actor=self.actor,
            tenant=self.tenant,
        )
        self.context = ExecutionContext(
            actor=self.actor,
            tenant=self.tenant,
            channel="mcp",
            disclosure_purpose="restaurant_operations",
            request_id="confirmed-request-1",
            correlation_id="confirmed-correlation-1",
            idempotency_key=self.challenge.idempotency_key,
        )
        self.evidence.approve(
            locator=self.locator,
            authenticated_actor=self.actor,
            tenant=self.tenant,
        )

    def execute(self, *, input_data=None, context=None):
        return self.executor.execute(
            dispatcher=self.dispatcher,
            locator=self.locator,
            capability_id="orders.update_status",
            version="1.0.0",
            input_data=self.input_data if input_data is None else input_data,
            context=self.context if context is None else context,
        )


class DjangoConfirmationExecutionTests(ConfirmationExecutionFixture, TestCase):
    def setUp(self):
        self.build_runtime()

    def test_consumption_domain_write_idempotency_and_success_audit_commit_together(self):
        result = self.execute()
        self.assertEqual(result.data, {"status": "ready"})
        self.assertEqual(self.handler_calls, [{"order_id": 42, "status": "ready"}])
        self.challenge.refresh_from_db()
        self.assertEqual(self.challenge.status, ConfirmationChallenge.Status.CONSUMED)
        self.assertEqual(
            IdempotencyRecord.objects.filter(scope="domain-order-write").count(),
            1,
        )
        self.assertEqual(
            IdempotencyRecord.objects.filter(
                scope="orders.update_status@1.0.0:user-17:business-9:no-session",
                key=self.context.idempotency_key,
                completed_at__isnull=False,
            ).count(),
            1,
        )
        self.assertEqual(
            AuditEvent.objects.filter(
                correlation_id=self.context.correlation_id,
                outcome="success",
            ).count(),
            1,
        )

    def test_retry_after_commit_replays_result_without_reconsuming_or_reexecuting(self):
        first = self.execute()
        retry_context = ExecutionContext(
            actor=self.actor,
            tenant=self.tenant,
            channel="mcp",
            disclosure_purpose="restaurant_operations",
            request_id="confirmed-request-retry",
            correlation_id="confirmed-correlation-retry",
            idempotency_key=self.context.idempotency_key,
        )
        second = self.execute(context=retry_context)
        self.assertEqual(first.data, second.data)
        self.assertEqual(second.meta["request_id"], "confirmed-request-retry")
        self.assertEqual(self.handler_calls, [{"order_id": 42, "status": "ready"}])
        self.challenge.refresh_from_db()
        self.assertEqual(self.challenge.status, ConfirmationChallenge.Status.CONSUMED)
        self.assertEqual(
            AuditEvent.objects.filter(outcome="success").count(),
            2,
        )

    def test_consumed_challenge_cannot_replay_a_different_payload(self):
        self.execute()
        with self.assertRaises(CapabilityError) as raised:
            self.execute(input_data={"order_id": 42, "status": "cancelled"})
        self.assertEqual(raised.exception.code, "CONFIRMATION_BINDING_MISMATCH")
        self.assertEqual(self.handler_calls, [{"order_id": 42, "status": "ready"}])
        self.assertEqual(AuditEvent.objects.filter(outcome="denied").count(), 1)

    def test_committed_retry_rechecks_current_permissions(self):
        self.execute()
        revoked_context = ExecutionContext(
            actor=ActorContext(
                ActorType.RESTAURANT_MEMBER,
                actor_id=self.actor.actor_id,
                permissions=frozenset(),
            ),
            tenant=self.tenant,
            channel="mcp",
            disclosure_purpose="restaurant_operations",
            request_id="confirmed-request-revoked",
            correlation_id="confirmed-correlation-revoked",
            idempotency_key=self.context.idempotency_key,
        )
        with self.assertRaises(CapabilityError) as raised:
            self.execute(context=revoked_context)
        self.assertEqual(raised.exception.code, "PERMISSION_DENIED")
        self.assertEqual(self.handler_calls, [{"order_id": 42, "status": "ready"}])
        self.assertEqual(
            AuditEvent.objects.filter(
                correlation_id=revoked_context.correlation_id,
                outcome="denied",
            ).count(),
            1,
        )

    def test_consumed_challenge_without_committed_result_fails_closed(self):
        with transaction.atomic():
            self.evidence.consume_for_execution(
                locator=self.locator,
                actor=self.actor,
                tenant=self.tenant,
                capability_id="orders.update_status",
                version="1.0.0",
                input_digest=payload_digest(self.input_data),
                idempotency_key=self.context.idempotency_key,
            )
        with self.assertRaises(CapabilityError) as raised:
            self.execute()
        self.assertEqual(raised.exception.code, "CONFIRMATION_REPLAY_UNAVAILABLE")
        self.assertEqual(self.handler_calls, [])
        self.assertEqual(
            AuditEvent.objects.filter(
                correlation_id=self.context.correlation_id,
                outcome="failed",
            ).count(),
            1,
        )

    def test_failed_domain_operation_rolls_back_consumption_and_writes_durable_failure_audit(self):
        self.fail_handler = True
        with self.assertRaises(CapabilityError) as raised:
            self.execute()
        self.assertEqual(raised.exception.code, "INTERNAL_ERROR")
        self.challenge.refresh_from_db()
        self.assertEqual(self.challenge.status, ConfirmationChallenge.Status.APPROVED)
        self.assertFalse(IdempotencyRecord.objects.filter(scope="domain-order-write").exists())
        self.assertFalse(
            IdempotencyRecord.objects.filter(
                scope="orders.update_status@1.0.0:user-17:business-9:no-session",
                key=self.context.idempotency_key,
            ).exists()
        )
        self.assertEqual(
            AuditEvent.objects.filter(
                correlation_id=self.context.correlation_id,
                outcome="failed",
            ).count(),
            1,
        )

    def test_success_audit_failure_rolls_back_operation_and_keeps_failure_audit(self):
        class FailSuccessAudit:
            def __init__(self):
                self.delegate = DjangoAuditSink()

            def record(self, event):
                if event.outcome == "success":
                    raise RuntimeError("simulated audit outage")
                self.delegate.record(event)

        self.dispatcher._audit_sink = FailSuccessAudit()
        with self.assertRaises(CapabilityError):
            self.execute()
        self.challenge.refresh_from_db()
        self.assertEqual(self.challenge.status, ConfirmationChallenge.Status.APPROVED)
        self.assertFalse(IdempotencyRecord.objects.filter(scope="domain-order-write").exists())
        self.assertEqual(
            AuditEvent.objects.filter(
                correlation_id=self.context.correlation_id,
                outcome="failed",
            ).count(),
            1,
        )


class PostgreSQLConfirmationExecutionConcurrencyTests(
    ConfirmationExecutionFixture, TransactionTestCase
):
    reset_sequences = True

    def setUp(self):
        self.build_runtime()

    def test_concurrent_retry_waits_for_commit_then_replays_same_result(self):
        if connection.vendor != "postgresql":
            self.skipTest("Confirmation row-lock serialization is validated on PostgreSQL.")
        self.handler_entered = Event()
        self.handler_release = Event()
        results = []
        errors = []
        second_started = Event()

        def invoke(second=False):
            close_old_connections()
            try:
                if second:
                    second_started.set()
                result = self.execute()
                results.append(result.data)
            except Exception as exc:
                errors.append(exc)
            finally:
                close_old_connections()

        first = Thread(target=invoke)
        first.start()
        self.assertTrue(self.handler_entered.wait(timeout=10))
        second = Thread(target=invoke, kwargs={"second": True})
        second.start()
        self.assertTrue(second_started.wait(timeout=10))
        self.handler_release.set()
        first.join(timeout=20)
        second.join(timeout=20)

        self.assertFalse(first.is_alive())
        self.assertFalse(second.is_alive())
        self.assertEqual(errors, [])
        self.assertEqual(results, [{"status": "ready"}, {"status": "ready"}])
        self.assertEqual(self.handler_calls, [{"order_id": 42, "status": "ready"}])
        self.assertEqual(IdempotencyRecord.objects.filter(scope="domain-order-write").count(), 1)
        self.assertEqual(AuditEvent.objects.filter(outcome="success").count(), 2)
