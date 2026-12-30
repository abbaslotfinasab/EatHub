from unittest import TestCase
from unittest.mock import patch

from capabilities.types import Availability, ConfirmationMode, Effect, IdempotencyMode
from mcp_sdk_spike.token_validation_contract import OAuthScopeDeniedError
from mcp_sdk_spike.restaurant_member_orders_composition import (
    RESTAURANT_MEMBER_ORDERS_PUBLICATION_ALLOWLIST,
    build_restaurant_member_orders_mcp_adapter,
    build_restaurant_member_orders_oauth_scope_policy,
    build_restaurant_member_orders_registry,
)


EXPECTED = {
    "orders.list",
    "orders.get",
    "orders.create_for_business",
    "orders.update",
    "orders.update_status",
    "orders.record_actual_consumption",
    "orders.record_payment",
    "orders.cancel",
    "orders.refund",
}


class RestaurantMemberOrdersCompositionTests(TestCase):
    def test_registry_and_publication_allowlist_cover_exactly_nine_tools(self):
        registry = build_restaurant_member_orders_registry()
        definitions = {
            item.capability_id: item
            for item in registry.definitions()
        }

        self.assertEqual(set(definitions), EXPECTED)
        self.assertEqual(set(RESTAURANT_MEMBER_ORDERS_PUBLICATION_ALLOWLIST), EXPECTED)
        self.assertEqual(
            {
                key: (key, "1.0.0")
                for key in EXPECTED
            },
            RESTAURANT_MEMBER_ORDERS_PUBLICATION_ALLOWLIST,
        )

    def test_reads_are_read_only_and_all_mutations_require_confirmation_and_idempotency(self):
        registry = build_restaurant_member_orders_registry()
        definitions = {
            item.capability_id: item
            for item in registry.definitions()
        }

        for capability_id in ("orders.list", "orders.get"):
            self.assertEqual(definitions[capability_id].effect, Effect.READ)
            self.assertEqual(definitions[capability_id].confirmation, ConfirmationMode.NONE)

        for capability_id in EXPECTED - {"orders.list", "orders.get"}:
            definition = definitions[capability_id]
            self.assertEqual(definition.effect, Effect.WRITE, capability_id)
            self.assertEqual(
                definition.confirmation,
                ConfirmationMode.EXPLICIT_USER,
                capability_id,
            )
            self.assertNotEqual(definition.idempotency, IdempotencyMode.NOT_APPLICABLE, capability_id)
            self.assertEqual(definition.availability, Availability.CONFIRMATION_ONLY)

    def test_oauth_scope_policy_separates_read_and_write_tools(self):
        policy = build_restaurant_member_orders_oauth_scope_policy()
        for capability_id in ("orders.list", "orders.get"):
            policy.authorize(
                capability_id=capability_id,
                granted_scopes=frozenset({"eathub:orders:read"}),
            )
        for capability_id in EXPECTED - {"orders.list", "orders.get"}:
            policy.authorize(
                capability_id=capability_id,
                granted_scopes=frozenset({"eathub:orders:write"}),
            )

        with self.assertRaises(OAuthScopeDeniedError):
            policy.authorize(
                capability_id="orders.refund",
                granted_scopes=frozenset({"eathub:orders:read"}),
            )

    @patch("mcp_sdk_spike.restaurant_member_orders_composition.build_django_mcp_capability_adapter")
    def test_single_adapter_receives_complete_registry_and_exact_allowlist(self, adapter_builder):
        sentinel = object()
        adapter_builder.return_value = sentinel

        result = build_restaurant_member_orders_mcp_adapter(
            token_validator=object(),
            principal_resolver=object(),
            expected_issuer="https://issuer.example",
            expected_audience="https://api.example/mcp",
            allowed_client_ids=frozenset({"chatgpt"}),
            confirmation_public_base_url="https://api.example/confirm",
            rate_limiter=object(),
        )

        self.assertIs(result, sentinel)
        kwargs = adapter_builder.call_args.kwargs
        self.assertEqual(
            set(kwargs["publication_allowlist"]),
            EXPECTED,
        )
        self.assertEqual(
            {
                item.capability_id
                for item in kwargs["registry"].definitions()
            },
            EXPECTED,
        )
        self.assertIsNotNone(kwargs["confirmation_coordinator"])
        self.assertEqual(kwargs["disclosure_purpose"], "restaurant_order_management")
