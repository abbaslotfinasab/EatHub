"""End-to-end adapter tests: guest binding must gate CapabilityDispatcher."""
import asyncio
import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from capabilities.registry import CapabilityDefinition, CapabilityRegistry
from capabilities.schema_validation import JsonSchema202012Validator
from capabilities.types import ActorType, Availability, Effect, Risk, TenantMode
from mcp.types import CallToolRequestParams

from mcp_sdk_spike.capability_adapter import McpCapabilityAdapter
from mcp_sdk_spike.composition import build_trusted_mcp_context_factory
from mcp_sdk_spike.token_validation_contract import (
    AccessTokenValidationError,
    OAuthScopePolicy,
    OAuthScopeRequirement,
    TokenPrincipalKind,
    ValidatedAccessToken,
)


class TokenValidator:
    def __init__(self, token, error=None):
        self.token = token
        self.error = error

    def validate_access_token(self, **_kwargs):
        if self.error is not None:
            raise self.error
        return self.token


class MemberResolver:
    def resolve(self, **_kwargs):
        raise AssertionError("Guest dispatch must not resolve ExternalIdentity.")


class SessionLookup:
    def __init__(self, session_id):
        self.session_id = session_id

    def resolve(self, *, table_session_id):
        if table_session_id != "42":
            return None
        return {
            "business_id": 7,
            "table_id": 19,
            "table_session_id": self.session_id,
            "expires_at": datetime.now(timezone.utc) + timedelta(minutes=10),
        }


class Dispatcher:
    def __init__(self):
        self.calls = []

    def invoke(self, **kwargs):
        self.calls.append(kwargs)
        return SimpleNamespace(data={"items": []})


class GuestMcpDispatchBoundaryTests(unittest.TestCase):
    def setUp(self):
        now = datetime.now(timezone.utc)
        self.token = ValidatedAccessToken(
            issuer="https://identity.example.test",
            subject="guest-session-subject",
            audience="https://api.eathub.example",
            client_id="mcp-client",
            principal_kind=TokenPrincipalKind.ANONYMOUS_CUSTOMER,
            scopes=frozenset({"menu:read"}),
            issued_at=now,
            expires_at=now + timedelta(minutes=5),
            table_session_id="42",
        )

    def build_adapter(self, *, resolved_session_id, token_error=None):
        definition = CapabilityDefinition(
            capability_id="menu.search_items",
            version="1.0.0",
            summary="Search menu items",
            description="Search the current restaurant menu.",
            input_schema={
                "type": "object",
                "properties": {"query": {"type": "string", "minLength": 1}},
                "required": ["query"],
                "additionalProperties": False,
            },
            output_schema={
                "type": "object",
                "properties": {"items": {"type": "array", "items": {"type": "object"}}},
                "required": ["items"],
                "additionalProperties": False,
            },
            handler=lambda _payload, _context: {"items": []},
            allowed_actor_types=frozenset({ActorType.ANONYMOUS_CUSTOMER}),
            tenant_mode=TenantMode.TABLE_SESSION,
            effect=Effect.READ,
            risk=Risk.LOW,
            # Guest access is controlled by actor type + TABLE_SESSION tenant
            # policy and OAuth scopes, never by granting member RBAC permissions.
            required_scopes=frozenset(),
            allowed_disclosure_purposes=frozenset({"restaurant_service"}),
            availability=Availability.IMPLEMENTED,
        )
        registry = CapabilityRegistry()
        registry.register(definition)
        dispatcher = Dispatcher()
        context_factory = build_trusted_mcp_context_factory(
            token_validator=TokenValidator(self.token, error=token_error),
            principal_resolver=MemberResolver(),
            expected_issuer="https://identity.example.test",
            expected_audience="https://api.eathub.example",
            allowed_client_ids=frozenset({"mcp-client"}),
            disclosure_purpose="restaurant_service",
            session_lookup=SessionLookup(resolved_session_id),
        )
        adapter = McpCapabilityAdapter(
            registry=registry,
            dispatcher=dispatcher,
            context_factory=context_factory,
            schema_validator=JsonSchema202012Validator(),
            oauth_scope_policy=OAuthScopePolicy((
                OAuthScopeRequirement(
                    capability_id="menu.search_items",
                    required_scopes=frozenset({"menu:read"}),
                ),
            )),
            publication_allowlist={
                "menu.search_items": ("menu.search_items", "1.0.0"),
            },
        )
        return adapter, dispatcher

    def request_context(self):
        return SimpleNamespace(
            request=SimpleNamespace(headers={
                "authorization": "Bearer validated-by-test-validator",
                "x-business-id": "attacker-selected-business",
            }),
            meta={"table_session_id": "999"},
            request_id="untrusted-protocol-id",
            session=SimpleNamespace(session_id="untrusted-transport-id"),
        )

    def test_mismatched_signed_session_reference_stops_before_dispatch(self):
        async def run():
            adapter, dispatcher = self.build_adapter(resolved_session_id=43)
            result = await adapter.call_tool(
                self.request_context(),
                CallToolRequestParams(name="menu.search_items", arguments={"query": "pizza"}),
            )
            self.assertTrue(result.is_error)
            self.assertEqual(
                result.structured_content["error"]["code"],
                "AUTHENTICATION_REQUIRED",
            )
            self.assertEqual(dispatcher.calls, [])
        asyncio.run(run())

    def test_invalid_bearer_is_auth_denied_and_never_dispatched(self):
        async def run():
            adapter, dispatcher = self.build_adapter(
                resolved_session_id=42,
                token_error=AccessTokenValidationError(),
            )
            result = await adapter.call_tool(
                self.request_context(),
                CallToolRequestParams(name="menu.search_items", arguments={"query": "pizza"}),
            )
            self.assertTrue(result.is_error)
            self.assertEqual(
                result.structured_content["error"]["code"],
                "AUTHENTICATION_REQUIRED",
            )
            self.assertFalse(result.structured_content["error"]["retryable"])
            self.assertEqual(dispatcher.calls, [])
        asyncio.run(run())

    def test_valid_signed_session_binding_dispatches_with_server_derived_guest_context(self):
        async def run():
            adapter, dispatcher = self.build_adapter(resolved_session_id=42)
            result = await adapter.call_tool(
                self.request_context(),
                CallToolRequestParams(name="menu.search_items", arguments={"query": "pizza"}),
            )
            self.assertFalse(result.is_error)
            self.assertEqual(len(dispatcher.calls), 1)
            context = dispatcher.calls[0]["context"]
            self.assertEqual(context.actor.actor_type, ActorType.ANONYMOUS_CUSTOMER)
            self.assertEqual(context.actor.actor_id, "table-session:42")
            self.assertEqual(context.actor.permissions, frozenset())
            self.assertEqual(context.tenant.business_id, "7")
            self.assertEqual(context.tenant.table_session_id, "42")
        asyncio.run(run())


if __name__ == "__main__":
    unittest.main()
