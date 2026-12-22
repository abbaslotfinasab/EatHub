from django.test import SimpleTestCase

from capabilities.dispatcher import CapabilityDispatcher
from capabilities.policy import CapabilityPolicy
from capabilities.registry import CapabilityDefinition, CapabilityRegistry
from capabilities.schema_validation import JsonSchema202012Validator
from capabilities.types import (
    ActorContext,
    ActorType,
    Availability,
    CapabilityError,
    Effect,
    ExecutionContext,
    GuestWriteMode,
    IdempotencyMode,
    Risk,
    TenantContext,
    TenantMode,
)


class _Audit:
    def __init__(self):
        self.events = []

    def record(self, event):
        self.events.append(event)


class _RateLimiter:
    def check(self, **_kwargs):
        return None


class _Idempotency:
    def execute_once(self, *, operation, **_kwargs):
        return operation()


class _AtomicUnitOfWork:
    def run(self, operation):
        return operation()


class _GuestGuard:
    def __init__(self):
        self.calls = 0

    def execute(self, *, context, operation):
        self.calls += 1
        return operation()


def _definition(*, guest_write_mode=GuestWriteMode.DISABLED):
    return CapabilityDefinition(
        capability_id="cart.create_draft",
        version="1.0.0",
        summary="Create a table-session cart draft",
        description="Create an empty cart draft owned by the active TableSession.",
        input_schema={
            "type": "object",
            "properties": {},
            "additionalProperties": False,
        },
        output_schema={
            "type": "object",
            "properties": {"ok": {"type": "boolean"}},
            "required": ["ok"],
            "additionalProperties": False,
        },
        handler=lambda _payload, _context: {"ok": True},
        allowed_actor_types=frozenset({ActorType.ANONYMOUS_CUSTOMER}),
        tenant_mode=TenantMode.TABLE_SESSION,
        effect=Effect.WRITE,
        risk=Risk.MEDIUM,
        idempotency=IdempotencyMode.REQUIRED,
        data_classification="confidential",
        allowed_disclosure_purposes=frozenset({"customer_ordering"}),
        rate_limit_class="cart_draft_mutation",
        availability=Availability.IMPLEMENTED,
        guest_write_mode=guest_write_mode,
    )


def _context(*, actor_type=ActorType.ANONYMOUS_CUSTOMER, actor_id="table-session:42"):
    return ExecutionContext(
        actor=ActorContext(actor_type=actor_type, actor_id=actor_id),
        tenant=TenantContext(business_id="7", table_session_id="42"),
        channel="mcp",
        disclosure_purpose="customer_ordering",
        request_id="request-1",
        correlation_id="correlation-1",
        idempotency_key="cart-create-key-1",
    )


def _dispatcher(definition, guard):
    registry = CapabilityRegistry()
    registry.register(definition)
    return CapabilityDispatcher(
        registry=registry,
        validator=JsonSchema202012Validator(),
        policy=CapabilityPolicy(),
        audit_sink=_Audit(),
        rate_limiter=_RateLimiter(),
        idempotency_store=_Idempotency(),
        atomic_unit_of_work=_AtomicUnitOfWork(),
        guest_invocation_guard=guard,
    )


class GuestTransactionalWriteContractTests(SimpleTestCase):
    def test_table_session_write_is_denied_without_explicit_database_only_opt_in(self):
        guard = _GuestGuard()
        dispatcher = _dispatcher(_definition(), guard)

        with self.assertRaises(CapabilityError) as raised:
            dispatcher.invoke(
                capability_id="cart.create_draft",
                version="1.0.0",
                input_data={},
                context=_context(),
            )

        self.assertEqual(raised.exception.code, "GUEST_WRITE_NOT_SUPPORTED")
        self.assertEqual(guard.calls, 0)

    def test_opted_in_database_only_write_runs_inside_guest_guard(self):
        guard = _GuestGuard()
        dispatcher = _dispatcher(
            _definition(guest_write_mode=GuestWriteMode.DATABASE_ONLY),
            guard,
        )

        result = dispatcher.invoke(
            capability_id="cart.create_draft",
            version="1.0.0",
            input_data={},
            context=_context(),
        )

        self.assertEqual(result.data, {"ok": True})
        self.assertEqual(guard.calls, 1)

    def test_customer_actor_table_session_write_uses_same_guard(self):
        guard = _GuestGuard()
        definition = _definition(guest_write_mode=GuestWriteMode.DATABASE_ONLY)
        definition = CapabilityDefinition(
            **{
                **definition.__dict__,
                "allowed_actor_types": frozenset({
                    ActorType.ANONYMOUS_CUSTOMER, ActorType.CUSTOMER,
                }),
            }
        )
        dispatcher = _dispatcher(definition, guard)

        result = dispatcher.invoke(
            capability_id="cart.create_draft",
            version="1.0.0",
            input_data={},
            context=_context(actor_type=ActorType.CUSTOMER, actor_id="customer:17"),
        )

        self.assertEqual(result.data, {"ok": True})
        self.assertEqual(guard.calls, 1)

    def test_database_only_mode_rejects_non_table_or_high_risk_definitions(self):
        base = _definition(guest_write_mode=GuestWriteMode.DATABASE_ONLY)

        with self.assertRaises(ValueError):
            CapabilityDefinition(
                **{**base.__dict__, "tenant_mode": TenantMode.REQUIRED}
            )
        with self.assertRaises(ValueError):
            CapabilityDefinition(
                **{**base.__dict__, "risk": Risk.HIGH}
            )
