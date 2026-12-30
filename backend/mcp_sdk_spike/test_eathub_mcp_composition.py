from types import SimpleNamespace
from unittest import TestCase

from capabilities.types import ActorContext, ActorType, ExecutionContext, TenantContext
from mcp_sdk_spike.capability_adapter import McpCapabilityAdapter
from mcp_sdk_spike.eathub_mcp_composition import (
    EATHUB_MCP_DISCLOSURE_PURPOSES,
    EATHUB_MCP_PUBLICATION_ALLOWLIST,
    build_eathub_mcp_oauth_scope_policy,
    build_eathub_mcp_registry,
)
from mcp_sdk_spike.token_validation_contract import OAuthScopeDeniedError
from mcp_sdk_spike.trusted_context_factory import McpOAuthTrustedContextFactory


class _Authenticator:
    def __init__(self):
        self.purposes = []

    def authenticate(self, **kwargs):
        self.purposes.append(kwargs["disclosure_purpose"])
        return SimpleNamespace(
            execution=ExecutionContext(
                actor=ActorContext(ActorType.RESTAURANT_MEMBER, actor_id="7"),
                tenant=TenantContext(business_id="11"),
                channel="mcp",
                disclosure_purpose=kwargs["disclosure_purpose"],
                request_id=kwargs["request_id"],
                correlation_id=kwargs["correlation_id"],
            ),
            oauth_scopes=frozenset({"eathub:mcp:read"}),
        )


class UnifiedEatHubMcpCompositionTests(TestCase):
    def setUp(self):
        self.registry = build_eathub_mcp_registry()

    def test_registry_and_publication_allowlist_are_exactly_aligned(self):
        actual = {
            (definition.capability_id, definition.version)
            for definition in self.registry.definitions()
        }
        self.assertEqual(actual, set(EATHUB_MCP_PUBLICATION_ALLOWLIST.values()))
        self.assertEqual(len(actual), 22)
        self.assertEqual(
            set(EATHUB_MCP_DISCLOSURE_PURPOSES),
            set(EATHUB_MCP_PUBLICATION_ALLOWLIST),
        )

    def test_all_writes_remain_confirmation_gated_and_reads_remain_read_only(self):
        from capabilities.types import Availability, ConfirmationMode, Effect

        for definition in self.registry.definitions():
            with self.subTest(capability=definition.capability_id):
                if definition.effect == Effect.WRITE:
                    self.assertIn(
                        definition.availability,
                        {Availability.CONFIRMATION_ONLY, Availability.IMPLEMENTED},
                    )
                    if definition.availability == Availability.CONFIRMATION_ONLY:
                        self.assertEqual(definition.confirmation, ConfirmationMode.EXPLICIT_USER)
                else:
                    self.assertEqual(definition.availability, Availability.IMPLEMENTED)

    def test_scope_policy_requires_each_capability_mapping(self):
        policy = build_eathub_mcp_oauth_scope_policy()
        policy.authorize(
            capability_id="orders.list",
            granted_scopes=frozenset({"eathub:orders:read"}),
        )
        with self.assertRaises(OAuthScopeDeniedError):
            policy.authorize(
                capability_id="orders.list",
                granted_scopes=frozenset({"eathub:orders:write"}),
            )
        with self.assertRaises(OAuthScopeDeniedError):
            policy.authorize(
                capability_id="unknown.capability",
                granted_scopes=frozenset({"eathub:mcp:read"}),
            )

    def test_adapter_requires_exactly_one_static_disclosure_purpose_per_tool(self):
        context_factory = SimpleNamespace(resolve_for_purpose=lambda *_: None)
        kwargs = dict(
            registry=self.registry,
            dispatcher=SimpleNamespace(_registry=self.registry),
            context_factory=context_factory,
            schema_validator=object(),
            oauth_scope_policy=build_eathub_mcp_oauth_scope_policy(),
            publication_allowlist=EATHUB_MCP_PUBLICATION_ALLOWLIST,
            confirmation_coordinator=object(),
        )
        adapter = McpCapabilityAdapter(
            **kwargs,
            disclosure_purposes_by_capability=EATHUB_MCP_DISCLOSURE_PURPOSES,
        )
        self.assertEqual(len(adapter._published), 22)
        for capability_id, purpose in EATHUB_MCP_DISCLOSURE_PURPOSES.items():
            definition = self.registry.resolve(
                capability_id,
                EATHUB_MCP_PUBLICATION_ALLOWLIST[capability_id][1],
            )
            self.assertIn(purpose, definition.allowed_disclosure_purposes)
        with self.assertRaises(ValueError):
            McpCapabilityAdapter(
                **kwargs,
                disclosure_purposes_by_capability={
                    key: value
                    for key, value in EATHUB_MCP_DISCLOSURE_PURPOSES.items()
                    if key != "orders.refund"
                },
            )

    def test_context_factory_uses_only_the_server_selected_disclosure_purpose(self):
        authenticator = _Authenticator()
        factory = McpOAuthTrustedContextFactory(
            authenticator=authenticator,
            disclosure_purpose="legacy_default",
        )
        request = SimpleNamespace(
            request=SimpleNamespace(
                headers={
                    "authorization": "Bearer verified-token",
                    "x-business-id": "11",
                }
            )
        )
        result = factory.resolve_for_purpose(request, "business_menu_management")
        self.assertEqual(authenticator.purposes, ["business_menu_management"])
        self.assertEqual(
            result.execution.disclosure_purpose,
            "business_menu_management",
        )
