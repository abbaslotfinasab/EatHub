from types import SimpleNamespace
from unittest import TestCase

from accounts.capabilities.business_memberships import (
    DISCLOSURE_PURPOSE,
    INPUT_SCHEMA,
    MAX_BUSINESSES,
    OUTPUT_SCHEMA,
    VERSION,
    build_business_memberships_capability_registry,
)
from capabilities.policy import CapabilityPolicy
from capabilities.schema_validation import JsonSchema202012Validator
from capabilities.types import (
    ActorContext,
    ActorType,
    CapabilityError,
    Effect,
    ExecutionContext,
    IdempotencyMode,
    Risk,
    TenantContext,
    TenantMode,
)


def context(*, actor_id="41"):
    return ExecutionContext(
        actor=ActorContext(
            actor_type=ActorType.RESTAURANT_MEMBER,
            actor_id=actor_id,
            permissions=frozenset(),
        ),
        tenant=TenantContext(),
        channel="mcp",
        disclosure_purpose=DISCLOSURE_PURPOSE,
        request_id="request-1",
        correlation_id="correlation-1",
    )


class BusinessMembershipsCapabilityTests(TestCase):
    def setUp(self):
        self.rows = [
            SimpleNamespace(
                business_id=index,
                business=SimpleNamespace(name=f"Business {index}"),
                role_code="OWNER" if index == 1 else "MANAGER",
            )
            for index in range(1, MAX_BUSINESSES + 2)
        ]
        self.calls = []
        self.resolver = SimpleNamespace(
            list_active_memberships=lambda **kwargs: (
                self.calls.append(kwargs)
                or tuple(self.rows[kwargs["offset"]:kwargs["offset"] + kwargs["limit"]])
            )
        )
        self.definition = build_business_memberships_capability_registry(
            resolver=self.resolver
        ).resolve("businesses.list_mine", VERSION)
        self.validator = JsonSchema202012Validator()

    def test_is_account_scoped_read_only_capability(self):
        self.assertEqual(self.definition.allowed_actor_types, frozenset({ActorType.RESTAURANT_MEMBER}))
        self.assertEqual(self.definition.tenant_mode, TenantMode.PUBLIC)
        self.assertEqual(self.definition.effect, Effect.READ)
        self.assertEqual(self.definition.risk, Risk.LOW)
        self.assertEqual(self.definition.required_scopes, frozenset())
        self.assertEqual(self.definition.idempotency, IdempotencyMode.NOT_APPLICABLE)

    def test_policy_accepts_verified_account_without_tenant(self):
        CapabilityPolicy().authorize(
            self.definition,
            context(),
            {},
            require_confirmation=False,
        )

    def test_handler_uses_authenticated_account_and_bounded_server_query(self):
        result = self.definition.handler({"page": 1, "page_size": MAX_BUSINESSES}, context())
        self.assertEqual(self.calls, [{
            "user_id": 41, "limit": MAX_BUSINESSES + 1, "offset": 0
        }])
        self.assertEqual(len(result["businesses"]), MAX_BUSINESSES)
        self.assertEqual((result["page"], result["page_size"]), (1, MAX_BUSINESSES))
        self.assertTrue(result["has_more"])
        self.assertEqual(result["businesses"][0], {
            "business_id": 1,
            "business_name": "Business 1",
            "role": "OWNER",
        })
        self.validator.validate(result, OUTPUT_SCHEMA)

    def test_client_cannot_choose_account_or_business(self):
        for payload in (
            {"user_id": 999},
            {"business_id": 999},
            {"tenant_id": 999},
        ):
            with self.subTest(payload=payload), self.assertRaises(CapabilityError):
                self.validator.validate(payload, INPUT_SCHEMA)

    def test_second_page_uses_server_bounded_offset(self):
        result = self.definition.handler({"page": 2, "page_size": 10}, context())
        self.assertEqual(self.calls, [{
            "user_id": 41, "limit": 11, "offset": 10
        }])
        self.assertEqual(result["businesses"][0]["business_id"], 11)
        # The fixture contains 101 rows, so page 2 still has more than 10 remaining.
        self.assertTrue(result["has_more"])
        self.validator.validate(result, OUTPUT_SCHEMA)

    def test_page_bounds_are_enforced(self):
        for payload in ({"page": 0}, {"page": 100001}, {"page_size": 101}):
            with self.subTest(payload=payload), self.assertRaises(CapabilityError):
                self.definition.handler(payload, context())

    def test_invalid_authenticated_actor_is_rejected(self):
        with self.assertRaises(CapabilityError) as raised:
            self.definition.handler({}, context(actor_id=None))
        self.assertEqual(raised.exception.code, "AUTHENTICATION_REQUIRED")
