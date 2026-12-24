from django.test import SimpleTestCase

from capabilities.dispatcher import CapabilityDispatcher
from capabilities.policy import CapabilityPolicy
from capabilities.ports import InvocationAuditEvent
from capabilities.registry import CapabilityDefinition, CapabilityRegistry
from capabilities.schema_validation import JsonSchema202012Validator
from capabilities.types import (
    ActorContext, ActorType, Availability, CapabilityError, ConfirmationMode,
    Effect, ExecutionContext, IdempotencyMode, OperationEvidence, Risk,
    TenantContext, TenantMode, payload_digest,
)


INPUT_SCHEMA = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "type": "object",
    "additionalProperties": False,
    "required": ["name"],
    "properties": {"name": {"type": "string", "minLength": 1, "maxLength": 40}},
}
OUTPUT_SCHEMA = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "type": "object",
    "additionalProperties": False,
    "required": ["message"],
    "properties": {"message": {"type": "string"}},
}


class FakeAuditSink:
    def __init__(self):
        self.events = []

    def record(self, event: InvocationAuditEvent):
        self.events.append(event)


class FakeRateLimiter:
    def __init__(self):
        self.calls = []

    def check(self, *, rate_limit_class, context):
        self.calls.append((rate_limit_class, context.correlation_id))


class FakeAtomicUnitOfWork:
    def run(self, operation):
        return operation()


class FakeIdempotencyStore:
    def __init__(self):
        self.results = {}

    def execute_once(self, *, scope, key, fingerprint, operation):
        identity = (scope, key)
        if identity in self.results:
            previous_fingerprint, result = self.results[identity]
            if previous_fingerprint != fingerprint:
                raise CapabilityError("IDEMPOTENCY_CONFLICT", "The idempotency key was reused.")
            return result
        result = operation()
        self.results[identity] = (fingerprint, result)
        return result

    def get_completed_result(self, *, scope, key, fingerprint):
        identity = (scope, key)
        if identity not in self.results:
            return None
        previous_fingerprint, result = self.results[identity]
        if previous_fingerprint != fingerprint:
            raise CapabilityError("IDEMPOTENCY_CONFLICT", "The idempotency key was reused.")
        return result


class CapabilityRuntimeTests(SimpleTestCase):
    def setUp(self):
        self.calls = []
        self.audit = FakeAuditSink()
        self.rate_limiter = FakeRateLimiter()
        self.idempotency = FakeIdempotencyStore()
        self.registry = CapabilityRegistry()
        self.dispatcher = CapabilityDispatcher(
            registry=self.registry,
            validator=JsonSchema202012Validator(),
            policy=CapabilityPolicy(),
            audit_sink=self.audit,
            rate_limiter=self.rate_limiter,
            idempotency_store=self.idempotency, atomic_unit_of_work=FakeAtomicUnitOfWork(),
        )
        self.input_data = {"name": "guest"}
        self.context = ExecutionContext(
            actor=ActorContext(ActorType.ANONYMOUS_CUSTOMER),
            tenant=TenantContext(),
            channel="test", disclosure_purpose="customer_restaurant_discovery",
            request_id="request-0001",
            correlation_id="correlation-0001",
        )

    def register(self, **overrides):
        values = {
            "capability_id": "restaurant.get_profile",
            "version": "1.0.0",
            "summary": "Read a public restaurant profile",
            "description": "Returns only the public restaurant projection.",
            "input_schema": INPUT_SCHEMA,
            "output_schema": OUTPUT_SCHEMA,
            "handler": lambda data, context: self._handle(data, context),
            "allowed_actor_types": frozenset({ActorType.ANONYMOUS_CUSTOMER}),
            "tenant_mode": TenantMode.PUBLIC,
            "effect": Effect.READ,
            "risk": Risk.LOW,
            "allowed_disclosure_purposes": frozenset({"customer_restaurant_discovery"}),
            "availability": Availability.IMPLEMENTED,
        }
        values.update(overrides)
        definition = CapabilityDefinition(**values)
        self.registry.register(definition)
        return definition

    def _handle(self, data, context):
        self.calls.append((dict(data), context.correlation_id))
        return {"message": f"hello {data['name']}"}

    def invoke(self, *, input_data=None, context=None, capability_id="restaurant.get_profile", version="1.0.0"):
        return self.dispatcher.invoke(
            capability_id=capability_id,
            version=version,
            input_data=self.input_data if input_data is None else input_data,
            context=self.context if context is None else context,
        )

    def assert_code(self, code, callback):
        with self.assertRaises(CapabilityError) as raised:
            callback()
        self.assertEqual(raised.exception.code, code)

    def test_confirmation_only_preflight_authorizes_without_executing_handler(self):
        preflight_calls = []
        self.register(
            allowed_actor_types=frozenset({ActorType.RESTAURANT_MEMBER}),
            tenant_mode=TenantMode.REQUIRED,
            effect=Effect.WRITE,
            confirmation=ConfirmationMode.EXPLICIT_USER,
            idempotency=IdempotencyMode.REQUIRED,
            required_scopes=frozenset({"orders.update"}),
            allowed_disclosure_purposes=frozenset({"restaurant_order_management"}),
            availability=Availability.CONFIRMATION_ONLY,
            preflight_handler=lambda data, context: preflight_calls.append(
                (dict(data), context.actor.actor_id)
            ),
        )
        context = ExecutionContext(
            actor=ActorContext(
                ActorType.RESTAURANT_MEMBER,
                actor_id="17",
                permissions=frozenset({"orders.update"}),
            ),
            tenant=TenantContext(business_id="9"),
            channel="mcp",
            disclosure_purpose="restaurant_order_management",
            request_id="confirmation-request",
            correlation_id="confirmation-correlation",
        )

        definition, normalized = self.dispatcher.prepare_confirmation_request(
            capability_id="restaurant.get_profile",
            version="1.0.0",
            input_data=self.input_data,
            context=context,
        )

        self.assertEqual(definition.availability, Availability.CONFIRMATION_ONLY)
        self.assertEqual(normalized, self.input_data)
        self.assertEqual(preflight_calls, [({"name": "guest"}, "17")])
        self.assertEqual(self.calls, [])
        self.assertEqual(
            self.rate_limiter.calls[-1],
            ("default", "confirmation-correlation"),
        )
        self.assertEqual(self.audit.events, [])

        self.assert_code(
            "CAPABILITY_DISABLED",
            lambda: self.dispatcher.invoke(
                capability_id="restaurant.get_profile",
                version="1.0.0",
                input_data=self.input_data,
                context=context,
            ),
        )
        self.assertEqual(self.calls, [])

    def test_confirmation_only_write_executes_only_with_exact_approval_evidence(self):
        self.register(
            allowed_actor_types=frozenset({ActorType.RESTAURANT_MEMBER}),
            tenant_mode=TenantMode.REQUIRED,
            effect=Effect.WRITE,
            confirmation=ConfirmationMode.EXPLICIT_USER,
            idempotency=IdempotencyMode.REQUIRED,
            required_scopes=frozenset({"orders.update"}),
            allowed_disclosure_purposes=frozenset({"restaurant_order_management"}),
            availability=Availability.CONFIRMATION_ONLY,
            preflight_handler=lambda data, context: None,
        )
        actor = ActorContext(
            ActorType.RESTAURANT_MEMBER,
            actor_id="17",
            permissions=frozenset({"orders.update"}),
        )
        tenant = TenantContext(business_id="9")
        evidence = OperationEvidence(
            capability_id="restaurant.get_profile",
            version="1.0.0",
            input_digest=payload_digest(self.input_data),
            actor_id="17",
            business_id="9",
            verified_by_actor_id="17",
        )
        context = ExecutionContext(
            actor=actor,
            tenant=tenant,
            channel="mcp",
            disclosure_purpose="restaurant_order_management",
            request_id="confirmed-write",
            correlation_id="confirmed-write-correlation",
            idempotency_key="confirmation:challenge:secret",
            confirmation=evidence,
        )

        self.assert_code(
            "CAPABILITY_DISABLED",
            lambda: self.dispatcher.invoke(
                capability_id="restaurant.get_profile",
                version="1.0.0",
                input_data=self.input_data,
                context=ExecutionContext(
                    actor=actor,
                    tenant=tenant,
                    channel="mcp",
                    disclosure_purpose="restaurant_order_management",
                    request_id="unconfirmed-write",
                    correlation_id="unconfirmed-write-correlation",
                    idempotency_key="confirmation:missing",
                ),
            ),
        )
        result = self.dispatcher.invoke(
            capability_id="restaurant.get_profile",
            version="1.0.0",
            input_data=self.input_data,
            context=context,
        )
        self.assertEqual(result.data, {"message": "hello guest"})
        self.assertEqual(len(self.calls), 1)

    def test_confirmation_preflight_fails_closed_without_pure_preflight(self):
        self.register(
            effect=Effect.WRITE,
            confirmation=ConfirmationMode.EXPLICIT_USER,
            idempotency=IdempotencyMode.REQUIRED,
            availability=Availability.CONFIRMATION_ONLY,
        )
        context = ExecutionContext(
            actor=ActorContext(ActorType.CUSTOMER, actor_id="customer-1"),
            tenant=TenantContext(business_id="business-1"),
            channel="mcp",
            disclosure_purpose="customer_restaurant_discovery",
            request_id="confirmation-request",
            correlation_id="confirmation-correlation",
        )
        self.assert_code(
            "CONFIRMATION_NOT_AVAILABLE",
            lambda: self.dispatcher.prepare_confirmation_request(
                capability_id="restaurant.get_profile",
                version="1.0.0",
                input_data=self.input_data,
                context=context,
            ),
        )
        self.assertEqual(self.calls, [])

    def test_confirmation_preflight_requires_execution_backends_before_challenge(self):
        self.register(
            allowed_actor_types=frozenset({ActorType.RESTAURANT_MEMBER}),
            tenant_mode=TenantMode.REQUIRED,
            effect=Effect.WRITE,
            confirmation=ConfirmationMode.EXPLICIT_USER,
            idempotency=IdempotencyMode.REQUIRED,
            required_scopes=frozenset({"orders.update"}),
            allowed_disclosure_purposes=frozenset({"restaurant_order_management"}),
            availability=Availability.CONFIRMATION_ONLY,
            preflight_handler=lambda data, context: None,
        )
        self.dispatcher = CapabilityDispatcher(
            registry=self.registry,
            validator=JsonSchema202012Validator(),
            policy=CapabilityPolicy(),
            audit_sink=self.audit,
            rate_limiter=self.rate_limiter,
            idempotency_store=None,
            atomic_unit_of_work=FakeAtomicUnitOfWork(),
        )
        context = ExecutionContext(
            actor=ActorContext(
                ActorType.RESTAURANT_MEMBER,
                actor_id="17",
                permissions=frozenset({"orders.update"}),
            ),
            tenant=TenantContext(business_id="9"),
            channel="mcp",
            disclosure_purpose="restaurant_order_management",
            request_id="confirmation-request",
            correlation_id="confirmation-correlation",
        )
        self.assert_code(
            "IDEMPOTENCY_BACKEND_UNAVAILABLE",
            lambda: self.dispatcher.prepare_confirmation_request(
                capability_id="restaurant.get_profile",
                version="1.0.0",
                input_data=self.input_data,
                context=context,
            ),
        )
        self.assertEqual(self.calls, [])

    def test_confirmation_preflight_rechecks_scopes_and_transition_permissions(self):
        preflight_calls = []
        self.register(
            allowed_actor_types=frozenset({ActorType.RESTAURANT_MEMBER}),
            tenant_mode=TenantMode.REQUIRED,
            effect=Effect.WRITE,
            confirmation=ConfirmationMode.EXPLICIT_USER,
            idempotency=IdempotencyMode.REQUIRED,
            required_scopes=frozenset({"orders.update"}),
            allowed_disclosure_purposes=frozenset({"restaurant_order_management"}),
            availability=Availability.CONFIRMATION_ONLY,
            preflight_handler=lambda data, context: preflight_calls.append(data),
        )
        context = ExecutionContext(
            actor=ActorContext(
                ActorType.RESTAURANT_MEMBER,
                actor_id="17",
                permissions=frozenset(),
            ),
            tenant=TenantContext(business_id="9"),
            channel="mcp",
            disclosure_purpose="restaurant_order_management",
            request_id="confirmation-request",
            correlation_id="confirmation-correlation",
        )
        self.assert_code(
            "PERMISSION_DENIED",
            lambda: self.dispatcher.prepare_confirmation_request(
                capability_id="restaurant.get_profile",
                version="1.0.0",
                input_data=self.input_data,
                context=context,
            ),
        )
        self.assertEqual(preflight_calls, [])
        self.assertEqual(self.calls, [])

    def test_registry_is_exact_versioned_and_deny_by_default(self):
        self.assert_code("CAPABILITY_NOT_FOUND", lambda: self.invoke())
        self.register()
        self.assert_code("CONTRACT_VERSION_UNSUPPORTED", lambda: self.invoke(version="2.0.0"))
        self.assert_code("CAPABILITY_NOT_FOUND", lambda: self.invoke(capability_id="platform_admin.*"))

    def test_duplicate_and_wildcard_registration_are_rejected(self):
        self.register()
        with self.assertRaises(ValueError):
            self.register()
        with self.assertRaises(ValueError):
            CapabilityDefinition(
                capability_id="restaurant.*", version="1.0.0", summary="x", description="x",
                input_schema=INPUT_SCHEMA, output_schema=OUTPUT_SCHEMA, handler=lambda *_: {},
                allowed_actor_types=frozenset({ActorType.SYSTEM}), tenant_mode=TenantMode.PLATFORM,
            )

    def test_proposed_capability_is_not_executable(self):
        self.register(availability=Availability.PROPOSED)
        self.assert_code("CAPABILITY_DISABLED", lambda: self.invoke())
        self.assertEqual(self.calls, [])

    def test_actor_tenant_and_scope_are_enforced_before_handler(self):
        self.register(allowed_actor_types=frozenset({ActorType.CUSTOMER}))
        self.assert_code("ACTOR_NOT_ALLOWED", lambda: self.invoke())

        self.registry = CapabilityRegistry()
        self.dispatcher = CapabilityDispatcher(
            registry=self.registry, validator=JsonSchema202012Validator(), policy=CapabilityPolicy(),
            audit_sink=self.audit, rate_limiter=self.rate_limiter, idempotency_store=self.idempotency,
        )
        self.register(allowed_actor_types=frozenset({ActorType.RESTAURANT_MEMBER}), tenant_mode=TenantMode.REQUIRED,
                      required_scopes=frozenset({"menu.read"}))
        restaurant_context = ExecutionContext(
            actor=ActorContext(ActorType.RESTAURANT_MEMBER, actor_id="staff-1", permissions=frozenset()),
            tenant=TenantContext(business_id="business-1"), channel="test", disclosure_purpose="customer_restaurant_discovery",
            request_id="request-0002", correlation_id="correlation-0002",
        )
        self.assert_code("PERMISSION_DENIED", lambda: self.invoke(context=restaurant_context))
        no_tenant = ExecutionContext(
            actor=ActorContext(ActorType.RESTAURANT_MEMBER, actor_id="staff-1", permissions=frozenset({"menu.read"})),
            tenant=TenantContext(), channel="test", disclosure_purpose="customer_restaurant_discovery", request_id="request-0003", correlation_id="correlation-0003",
        )
        self.assert_code("TENANT_CONTEXT_INVALID", lambda: self.invoke(context=no_tenant))
        self.assertEqual(self.calls, [])

    def test_table_session_requires_server_resolved_business_and_session(self):
        self.register(allowed_actor_types=frozenset({ActorType.CUSTOMER}), tenant_mode=TenantMode.TABLE_SESSION)
        customer = ExecutionContext(
            actor=ActorContext(ActorType.CUSTOMER, actor_id="customer-1"), tenant=TenantContext(business_id="b-1"),
            channel="chatgpt", disclosure_purpose="customer_restaurant_discovery", request_id="request-1", correlation_id="correlation-1",
        )
        self.assert_code("TENANT_CONTEXT_INVALID", lambda: self.invoke(context=customer))
        valid = ExecutionContext(
            actor=customer.actor, tenant=TenantContext(business_id="b-1", table_session_id="table-session-1"),
            channel="chatgpt", disclosure_purpose="customer_restaurant_discovery", request_id="request-2", correlation_id="correlation-2",
        )
        result = self.invoke(context=valid)
        self.assertEqual(result.data["message"], "hello guest")

    def test_guest_table_session_dispatch_requires_lifecycle_guard(self):
        self.register(
            allowed_actor_types=frozenset({ActorType.ANONYMOUS_CUSTOMER}),
            tenant_mode=TenantMode.TABLE_SESSION,
        )
        guest_context = ExecutionContext(
            actor=ActorContext(
                ActorType.ANONYMOUS_CUSTOMER,
                actor_id="table-session:41",
                permissions=frozenset(),
            ),
            tenant=TenantContext(business_id="7", table_session_id="41"),
            channel="mcp",
            disclosure_purpose="customer_restaurant_discovery",
            request_id="guest-request",
            correlation_id="guest-correlation",
        )
        self.assert_code(
            "GUEST_CONTEXT_GUARD_UNAVAILABLE",
            lambda: self.invoke(context=guest_context),
        )
        self.assertEqual(self.calls, [])

        class Guard:
            def __init__(self):
                self.contexts = []

            def execute(self, *, context, operation):
                self.contexts.append(context)
                return operation()

        guard = Guard()
        self.dispatcher = CapabilityDispatcher(
            registry=self.registry,
            validator=JsonSchema202012Validator(),
            policy=CapabilityPolicy(),
            audit_sink=self.audit,
            rate_limiter=self.rate_limiter,
            idempotency_store=self.idempotency,
            guest_invocation_guard=guard,
        )
        result = self.invoke(context=guest_context)
        self.assertEqual(result.data["message"], "hello guest")
        self.assertEqual(guard.contexts, [guest_context])

    def test_consent_and_confirmation_are_bound_to_exact_payload_and_actor(self):
        self.register(
            allowed_actor_types=frozenset({ActorType.CUSTOMER}),
            effect=Effect.WRITE, idempotency=IdempotencyMode.REQUIRED,
            confirmation=ConfirmationMode.EXPLICIT_USER, requires_consent=True,
        )
        actor = ActorContext(ActorType.CUSTOMER, actor_id="customer-1")
        tenant = TenantContext(business_id="business-1", table_session_id="session-1")
        digest = payload_digest(self.input_data)
        evidence = OperationEvidence(
            capability_id="restaurant.get_profile", version="1.0.0", input_digest=digest,
            actor_id="customer-1", business_id="business-1", table_session_id="session-1", verified_by_actor_id="customer-1",
        )
        valid_context = ExecutionContext(
            actor=actor, tenant=tenant, channel="chatgpt", disclosure_purpose="customer_restaurant_discovery", request_id="request-1",
            correlation_id="correlation-1", idempotency_key="idem-1", consent=evidence, confirmation=evidence,
        )
        self.assert_code("CONSENT_REQUIRED", lambda: self.invoke(context=valid_context.__class__(
            actor=actor, tenant=tenant, channel="chatgpt", disclosure_purpose="customer_restaurant_discovery", request_id="request-1", correlation_id="correlation-1",
            idempotency_key="idem-1", confirmation=evidence,
        )))
        self.assert_code("CONSENT_REQUIRED", lambda: self.invoke(
            input_data={"name": "different"}, context=valid_context,
        ))
        other_table_context = ExecutionContext(
            actor=actor, tenant=TenantContext(business_id="business-1", table_session_id="session-2"),
            channel="chatgpt", disclosure_purpose="customer_restaurant_discovery",
            request_id="request-other-table", correlation_id="correlation-other-table",
            idempotency_key="idem-other-table", consent=evidence, confirmation=evidence,
        )
        self.assert_code("CONSENT_REQUIRED", lambda: self.invoke(context=other_table_context))
        result = self.invoke(context=valid_context)
        self.assertEqual(result.data["message"], "hello guest")

    def test_schema_rejects_mass_assignment_and_output_overfetch(self):
        self.register()
        self.assert_code("VALIDATION_ERROR", lambda: self.invoke(input_data={"name": "guest", "business_id": "other"}))
        self.assertEqual(self.calls, [])

        self.registry = CapabilityRegistry()
        self.dispatcher = CapabilityDispatcher(
            registry=self.registry, validator=JsonSchema202012Validator(), policy=CapabilityPolicy(),
            audit_sink=self.audit, rate_limiter=self.rate_limiter, idempotency_store=self.idempotency,
        )
        self.register(handler=lambda *_: {"message": "safe", "internal_cost": 99})
        self.assert_code("VALIDATION_ERROR", lambda: self.invoke())

    def test_idempotent_write_replay_does_not_repeat_handler(self):
        self.register(effect=Effect.WRITE, idempotency=IdempotencyMode.REQUIRED)
        context = ExecutionContext(
            actor=self.context.actor, tenant=self.context.tenant, channel="test", disclosure_purpose="customer_restaurant_discovery", request_id="request-write",
            correlation_id="correlation-write", idempotency_key="idem-key-1",
        )
        first = self.invoke(context=context)
        second = self.invoke(context=context)
        self.assertEqual(first.data, second.data)
        self.assertEqual(len(self.calls), 1)
        self.assertEqual([event.outcome for event in self.audit.events[-2:]], ["success", "success"])

    def test_idempotency_key_reuse_with_different_payload_is_rejected(self):
        self.register(effect=Effect.WRITE, idempotency=IdempotencyMode.REQUIRED)
        context = ExecutionContext(
            actor=self.context.actor, tenant=self.context.tenant, channel="test", disclosure_purpose="customer_restaurant_discovery", request_id="request-write",
            correlation_id="correlation-write", idempotency_key="idem-key-1",
        )
        self.invoke(context=context)
        self.assert_code("IDEMPOTENCY_CONFLICT", lambda: self.invoke(input_data={"name": "another"}, context=context))

    def test_write_requires_idempotency_key_and_backend(self):
        self.register(effect=Effect.WRITE, idempotency=IdempotencyMode.REQUIRED)
        self.assert_code("IDEMPOTENCY_KEY_REQUIRED", lambda: self.invoke())
        self.dispatcher = CapabilityDispatcher(
            registry=self.registry, validator=JsonSchema202012Validator(), policy=CapabilityPolicy(),
            audit_sink=self.audit, rate_limiter=self.rate_limiter, idempotency_store=None, atomic_unit_of_work=FakeAtomicUnitOfWork(),
        )
        context = ExecutionContext(
            actor=self.context.actor, tenant=self.context.tenant, channel="test", disclosure_purpose="customer_restaurant_discovery", request_id="request-write",
            correlation_id="correlation-write", idempotency_key="idem-key-1",
        )
        self.assert_code("IDEMPOTENCY_BACKEND_UNAVAILABLE", lambda: self.invoke(context=context))
        self.assertEqual(self.calls, [])

    def test_rate_limit_and_audit_are_fail_closed(self):
        self.register()
        self.dispatcher = CapabilityDispatcher(
            registry=self.registry, validator=JsonSchema202012Validator(), policy=CapabilityPolicy(),
            audit_sink=self.audit, rate_limiter=None, idempotency_store=self.idempotency,
        )
        self.assert_code("RATE_LIMIT_BACKEND_UNAVAILABLE", lambda: self.invoke())
        self.assertEqual(self.calls, [])
        self.dispatcher = CapabilityDispatcher(
            registry=self.registry, validator=JsonSchema202012Validator(), policy=CapabilityPolicy(),
            audit_sink=None, rate_limiter=self.rate_limiter, idempotency_store=self.idempotency,
        )
        self.assert_code("AUDIT_BACKEND_UNAVAILABLE", lambda: self.invoke())
        self.assertEqual(self.calls, [])


    def test_disclosure_purpose_is_enforced(self):
        self.register()
        wrong_purpose = ExecutionContext(
            actor=self.context.actor, tenant=self.context.tenant, channel="test",
            disclosure_purpose="platform_analytics", request_id="request-purpose",
            correlation_id="correlation-purpose",
        )
        self.assert_code("DISCLOSURE_PURPOSE_NOT_ALLOWED", lambda: self.invoke(context=wrong_purpose))
        self.assertEqual(self.calls, [])

    def test_high_and_critical_risk_require_confirmation_policy(self):
        self.register(risk=Risk.HIGH, confirmation=ConfirmationMode.NONE)
        self.assert_code("RISK_POLICY_INVALID", lambda: self.invoke())
        self.assertEqual(self.calls, [])

        self.registry = CapabilityRegistry()
        self.dispatcher = CapabilityDispatcher(
            registry=self.registry, validator=JsonSchema202012Validator(), policy=CapabilityPolicy(),
            audit_sink=self.audit, rate_limiter=self.rate_limiter, idempotency_store=self.idempotency,
        )
        self.register(
            allowed_actor_types=frozenset({ActorType.RESTAURANT_MEMBER}),
            tenant_mode=TenantMode.REQUIRED, risk=Risk.CRITICAL,
            confirmation=ConfirmationMode.EXPLICIT_USER,
        )
        self.assert_code("RISK_POLICY_INVALID", lambda: self.invoke(context=ExecutionContext(
            actor=ActorContext(ActorType.RESTAURANT_MEMBER, actor_id="staff-1"),
            tenant=TenantContext(business_id="business-1"), channel="test",
            disclosure_purpose="customer_restaurant_discovery", request_id="request-critical",
            correlation_id="correlation-critical",
        )))

    def test_result_contains_only_canonical_metadata_and_correlation(self):
        self.register()
        result = self.invoke()
        self.assertEqual(result.meta, {
            "capability": "restaurant.get_profile", "version": "1.0.0",
            "request_id": "request-0001", "correlation_id": "correlation-0001",
        })
        self.assertEqual(self.audit.events[-1].correlation_id, "correlation-0001")
        self.assertEqual(self.rate_limiter.calls[-1], ("default", "correlation-0001"))
