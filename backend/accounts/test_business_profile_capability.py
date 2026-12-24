from types import SimpleNamespace
from unittest import TestCase

from accounts.application.get_business_profile import BusinessProfileNotFoundError
from accounts.capabilities.business_profile import (
    DISCLOSURE_PURPOSE,
    RATE_LIMIT_CLASS,
    VERSION,
    build_business_profile_capability_registry,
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
    TenantContext,
    TenantMode,
)


def context(*, business_id="73", actor_type=ActorType.RESTAURANT_MEMBER):
    return ExecutionContext(
        actor=ActorContext(actor_type=actor_type, actor_id="41"),
        tenant=TenantContext(business_id=business_id),
        channel="mcp",
        disclosure_purpose=DISCLOSURE_PURPOSE,
        request_id="request-1",
        correlation_id="correlation-1",
    )


class BusinessProfileCapabilityTests(TestCase):
    def setUp(self):
        self.use_case = SimpleNamespace(execute=lambda **kwargs: SimpleNamespace(
            id=73,
            name="EatHub Cafe",
            slug="eathub-cafe",
            logo_url=None,
            number="123",
            address="Main Street",
        ))
        self.registry = build_business_profile_capability_registry(use_case=self.use_case)
        self.definition = self.registry.resolve("businesses.get_profile", VERSION)

    def test_metadata_is_tenant_scoped_read_only_and_non_idempotent(self):
        self.assertEqual(self.definition.allowed_actor_types, frozenset({ActorType.RESTAURANT_MEMBER}))
        self.assertEqual(self.definition.tenant_mode, TenantMode.REQUIRED)
        self.assertEqual(self.definition.effect, Effect.READ)
        self.assertEqual(self.definition.idempotency, IdempotencyMode.NOT_APPLICABLE)
        self.assertEqual(self.definition.required_scopes, frozenset())
        self.assertEqual(self.definition.rate_limit_class, RATE_LIMIT_CLASS)

    def test_policy_requires_authenticated_restaurant_member_and_tenant(self):
        CapabilityPolicy().authorize(self.definition, context(), {})
        with self.assertRaises(CapabilityError):
            CapabilityPolicy().authorize(self.definition, context(business_id=None), {})
        with self.assertRaises(CapabilityError):
            CapabilityPolicy().authorize(
                self.definition,
                context(actor_type=ActorType.CUSTOMER),
                {},
            )

    def test_reads_only_the_business_from_trusted_tenant_context(self):
        result = self.definition.handler({}, context())
        self.assertEqual(result, {
            "business_id": 73,
            "name": "EatHub Cafe",
            "slug": "eathub-cafe",
            "logo_url": None,
            "number": "123",
            "address": "Main Street",
        })

    def test_rejects_client_selected_business_identity(self):
        self.assertFalse(self.definition.input_schema["additionalProperties"])
        self.assertEqual(self.definition.input_schema["properties"], {})
        with self.assertRaises(CapabilityError):
            JsonSchema202012Validator().validate(
                {"business_id": 999},
                self.definition.input_schema,
            )

    def test_missing_business_is_returned_as_safe_domain_error(self):
        class Missing:
            def execute(self, **kwargs):
                raise BusinessProfileNotFoundError()

        definition = build_business_profile_capability_registry(use_case=Missing()).resolve(
            "businesses.get_profile", VERSION
        )
        with self.assertRaises(CapabilityError) as raised:
            definition.handler({}, context())
        self.assertEqual(raised.exception.code, "BUSINESS_NOT_FOUND")
