from types import SimpleNamespace
from unittest import TestCase
from accounts.application.employee_role_update import EmployeeRoleUpdateDenied, EmployeeRoleUpdateUnavailable
from accounts.capabilities.employee_role_update import DISCLOSURE_PURPOSE, INPUT_SCHEMA, OUTPUT_SCHEMA, VERSION, build_employee_role_update_capability_registry
from capabilities.schema_validation import JsonSchema202012Validator
from capabilities.types import ActorContext, ActorType, CapabilityError, ExecutionContext, TenantContext


class EmployeeRoleUpdateCapabilityTests(TestCase):
    def setUp(self):
        self.calls = []
        self.service = type("Service", (), {"execute": lambda _s, **kw: self.calls.append(kw)})()
        self.definition = build_employee_role_update_capability_registry(service=self.service).resolve("employees.update_role", VERSION)
        self.context = ExecutionContext(actor=ActorContext(actor_type=ActorType.RESTAURANT_MEMBER, actor_id="7", permissions=frozenset({"employees.update"})), tenant=TenantContext(business_id="12"), channel="mcp", disclosure_purpose=DISCLOSURE_PURPOSE, request_id="r1", correlation_id="c1")

    def test_high_risk_explicit_confirmation_write(self):
        self.assertEqual(self.definition.effect.value, "write")
        self.assertEqual(self.definition.risk.value, "high")
        self.assertEqual(self.definition.confirmation.value, "explicit_user")
        self.assertEqual(self.definition.availability.value, "confirmation_only")

    def test_uses_trusted_context_and_allowlisted_payload(self):
        result = self.definition.handler({"membership_id": 20, "role_id": 3}, self.context)
        self.assertEqual(self.calls, [{"actor_id": 7, "business_id": 12, "membership_id": 20, "role_id": 3}])
        self.assertEqual(result, {"membership_id": 20, "updated": True})
        validator = JsonSchema202012Validator()
        for payload in ({"membership_id": 20, "role_id": 3, "business_id": 2}, {"membership_id": 20, "role_id": 3, "actor_id": 1}):
            with self.assertRaises(Exception):
                validator.validate(payload, INPUT_SCHEMA)
        validator.validate(result, OUTPUT_SCHEMA)

    def test_denial_and_unavailable_are_safe(self):
        denied = type("Denied", (), {"execute": lambda *_a, **_k: (_ for _ in ()).throw(EmployeeRoleUpdateDenied())})()
        definition = build_employee_role_update_capability_registry(service=denied).resolve("employees.update_role", VERSION)
        with self.assertRaises(CapabilityError):
            definition.handler({"membership_id": 20, "role_id": 3}, self.context)
        unavailable = type("Unavailable", (), {"execute": lambda *_a, **_k: (_ for _ in ()).throw(EmployeeRoleUpdateUnavailable())})()
        definition = build_employee_role_update_capability_registry(service=unavailable).resolve("employees.update_role", VERSION)
        with self.assertRaises(CapabilityError):
            definition.handler({"membership_id": 20, "role_id": 3}, self.context)
