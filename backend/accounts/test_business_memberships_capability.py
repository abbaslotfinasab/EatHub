from types import SimpleNamespace
from unittest import TestCase

from accounts.capabilities.business_memberships import (
    DISCLOSURE_PURPOSE, INPUT_SCHEMA, MAX_PAGE_SIZE, OUTPUT_SCHEMA, VERSION,
    build_business_memberships_capability_registry,
)
from capabilities.schema_validation import JsonSchema202012Validator
from capabilities.types import ActorType, CapabilityError, Effect, Risk, TenantMode, ExecutionContext, ActorContext, TenantContext


def context(actor_id="41"):
    return ExecutionContext(
        actor=ActorContext(actor_type=ActorType.RESTAURANT_MEMBER, actor_id=actor_id, permissions=frozenset()),
        tenant=TenantContext(), channel="mcp", disclosure_purpose=DISCLOSURE_PURPOSE,
        request_id="request-1", correlation_id="correlation-1",
    )


class BusinessMembershipsCapabilityTests(TestCase):
    def setUp(self):
        self.rows = [
            SimpleNamespace(business_id=i, business=SimpleNamespace(name=f"Business {i}"),
                            role_code="OWNER" if i == 1 else "MANAGER")
            for i in range(1, 122)
        ]
        self.calls = []
        self.resolver = SimpleNamespace(list_active_memberships=lambda **kw: (
            self.calls.append(kw) or tuple(self.rows[kw["offset"]:kw["offset"] + kw["limit"]])
        ))
        self.definition = build_business_memberships_capability_registry(resolver=self.resolver).resolve(
            "businesses.list_mine", VERSION
        )
        self.validator = JsonSchema202012Validator()

    def test_is_account_scoped_read_only_capability(self):
        self.assertEqual(self.definition.allowed_actor_types, frozenset({ActorType.RESTAURANT_MEMBER}))
        self.assertEqual(self.definition.tenant_mode, TenantMode.PUBLIC)
        self.assertEqual(self.definition.effect, Effect.READ)
        self.assertEqual(self.definition.risk, Risk.LOW)

    def test_uses_verified_actor_and_bounded_query(self):
        result = self.definition.handler({"page_size": MAX_PAGE_SIZE}, context())
        self.assertEqual(self.calls, [{"user_id": 41, "limit": 101, "offset": 0}])
        self.assertEqual(len(result["businesses"]), 100)
        self.assertTrue(result["has_more"])
        self.assertEqual(result["businesses"][0], {"business_id": 1, "business_name": "Business 1", "role": "OWNER"})
        self.validator.validate(result, OUTPUT_SCHEMA)

    def test_second_page_has_deterministic_offset_and_more_flag(self):
        result = self.definition.handler({"page": 2, "page_size": 10}, context())
        self.assertEqual(self.calls, [{"user_id": 41, "limit": 11, "offset": 10}])
        self.assertEqual(result["businesses"][0]["business_id"], 11)
        self.assertTrue(result["has_more"])
        self.validator.validate(result, OUTPUT_SCHEMA)

    def test_client_cannot_select_account_or_tenant(self):
        for payload in ({"user_id": 9}, {"business_id": 9}, {"tenant_id": 9}):
            with self.subTest(payload=payload), self.assertRaises(CapabilityError):
                self.validator.validate(payload, INPUT_SCHEMA)

    def test_rejects_invalid_actor_and_page_bounds(self):
        with self.assertRaises(CapabilityError):
            self.definition.handler({}, context(actor_id=None))
        for payload in ({"page": 0}, {"page": 100001}, {"page_size": 101}):
            with self.subTest(payload=payload), self.assertRaises(CapabilityError):
                self.definition.handler(payload, context())
