"""Security and contract tests for the isolated MCP capability adapter."""

import asyncio
import unittest
import threading
from contextlib import nullcontext
from dataclasses import dataclass, replace
from unittest.mock import patch
from types import SimpleNamespace

from mcp import Client

from capabilities.registry import CapabilityDefinition, CapabilityRegistry
from capabilities.schema_validation import JsonSchema202012Validator
from capabilities.types import (
    ActorContext,
    ActorType,
    Availability,
    ConfirmationMode,
    Effect,
    ExecutionContext,
    IdempotencyMode,
    Risk,
    TenantContext,
    TenantMode,
)
from mcp_sdk_spike.capability_adapter import McpCapabilityAdapter
from mcp_sdk_spike.token_validation_contract import (
    OAuthScopePolicy,
    OAuthScopeRequirement,
)


@dataclass(frozen=True)
class _Result:
    data: dict


class _Dispatcher:
    def __init__(self):
        self.calls = []
        self.preflight_calls = []
        self.pending_audits = []
        self.thread_ids = []

    def prepare_confirmation_request(self, **kwargs):
        self.preflight_calls.append(kwargs)
        return SimpleNamespace(
            capability_id=kwargs["capability_id"],
            version=kwargs["version"],
            effect=Effect.WRITE,
        ), dict(kwargs["input_data"])

    def record_confirmation_pending(self, **kwargs):
        self.pending_audits.append(kwargs)

    def invoke(self, **kwargs):
        self.thread_ids.append(threading.get_ident())
        self.calls.append(kwargs)
        return _Result(data={"items": [{"id": "menu-1"}]})


class _ConfirmationCoordinator:
    def __init__(self):
        self.calls = []

    def create_pending_confirmation(self, **kwargs):
        self.calls.append(kwargs)
        return {
            "status": "confirmation_required",
            "capability": kwargs["capability_id"],
            "version": kwargs["version"],
            "operation": {"title": "Update order status", "order_id": 91, "target_status": "ready"},
            "confirmation_url": "https://app.eathub.example/confirm/opaque-locator",
            "expires_at": "2026-12-24T18:05:00+00:00",
        }


class _ContextFactory:
    def __init__(self):
        self.thread_ids = []
        self.context = ExecutionContext(
            actor=ActorContext(
                actor_type=ActorType.RESTAURANT_MEMBER,
                actor_id="user-7",
                permissions=frozenset({"menu.read"}),
            ),
            tenant=TenantContext(business_id="business-3"),
            channel="mcp",
            disclosure_purpose="restaurant_service",
            request_id="request-1",
            correlation_id="correlation-1",
        )

    def resolve(self, _request_context):
        self.thread_ids.append(threading.get_ident())
        return SimpleNamespace(execution=self.context, oauth_scopes=frozenset({"menu:read"}))


def _definition(*, availability=Availability.IMPLEMENTED):
    return CapabilityDefinition(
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
        allowed_actor_types=frozenset({ActorType.RESTAURANT_MEMBER}),
        tenant_mode=TenantMode.REQUIRED,
        effect=Effect.READ,
        risk=Risk.LOW,
        required_scopes=frozenset({"menu.read"}),
        allowed_disclosure_purposes=frozenset({"restaurant_service"}),
        availability=availability,
    )


class McpCapabilityAdapterTests(unittest.TestCase):
    def _build(self, *, availability=Availability.IMPLEMENTED, oauth_scopes=frozenset({"menu:read"}), confirmation_coordinator=None):
        registry = CapabilityRegistry()
        definition = _definition(availability=Availability.IMPLEMENTED)
        if availability == Availability.CONFIRMATION_ONLY:
            definition = replace(
                definition,
                effect=Effect.WRITE,
                confirmation=ConfirmationMode.EXPLICIT_USER,
                idempotency=IdempotencyMode.REQUIRED,
                availability=Availability.CONFIRMATION_ONLY,
                preflight_handler=lambda _data, _context: None,
            )
        else:
            definition = replace(definition, availability=availability)
        registry.register(definition)
        dispatcher = _Dispatcher()
        context_factory = _ContextFactory()
        context_factory.resolve = lambda _ctx: (
            context_factory.thread_ids.append(threading.get_ident())
            or SimpleNamespace(
                execution=context_factory.context, oauth_scopes=oauth_scopes
            )
        )
        adapter = McpCapabilityAdapter(
            registry=registry,
            dispatcher=dispatcher,
            context_factory=context_factory,
            schema_validator=JsonSchema202012Validator(),
            confirmation_coordinator=confirmation_coordinator,
            oauth_scope_policy=OAuthScopePolicy((
                OAuthScopeRequirement(
                    capability_id="menu.search_items",
                    required_scopes=frozenset({"menu:read"}),
                ),
            )),
            publication_allowlist={
                "menu.search_items": ("menu.search_items", "1.0.0")
            },
        )
        return adapter, dispatcher

    def test_lists_only_explicitly_allowlisted_implemented_capabilities(self):
        async def run():
            adapter, _dispatcher = self._build()
            async with Client(adapter.build_server(), mode="auto") as client:
                listed = await client.list_tools()
                self.assertEqual(
                    [tool.name for tool in listed.tools],
                    ["menu.search_items"],
                )
                tool = listed.tools[0]
                self.assertTrue(tool.annotations.read_only_hint)
                self.assertFalse(tool.annotations.open_world_hint)

        asyncio.run(run())

    def test_dispatches_to_canonical_dispatcher_once(self):
        async def run():
            adapter, dispatcher = self._build()
            async with Client(adapter.build_server(), mode="auto") as client:
                result = await client.call_tool(
                    "menu.search_items",
                    {"query": "pizza"},
                )
                self.assertFalse(result.is_error)
                self.assertEqual(
                    result.structured_content,
                    {"items": [{"id": "menu-1"}]},
                )
                self.assertEqual(len(dispatcher.calls), 1)
                self.assertEqual(
                    dispatcher.calls[0]["capability_id"],
                    "menu.search_items",
                )
                self.assertEqual(dispatcher.calls[0]["version"], "1.0.0")
                self.assertEqual(
                    dispatcher.calls[0]["context"].channel,
                    "mcp",
                )

        asyncio.run(run())

    def test_sync_context_and_dispatch_run_off_the_event_loop_thread(self):
        async def run():
            adapter, dispatcher = self._build()
            event_loop_thread = threading.get_ident()
            async with Client(adapter.build_server(), mode="auto") as client:
                result = await client.call_tool(
                    "menu.search_items",
                    {"query": "pizza"},
                )
            self.assertFalse(result.is_error)
            self.assertEqual(len(dispatcher.thread_ids), 1)
            self.assertNotEqual(dispatcher.thread_ids[0], event_loop_thread)
            self.assertNotEqual(
                adapter._context_factory.thread_ids,
                [event_loop_thread],
            )
            self.assertEqual(
                adapter._context_factory.thread_ids,
                dispatcher.thread_ids,
            )

        asyncio.run(run())

    def test_rejects_authority_fields_before_dispatch(self):
        async def run():
            adapter, dispatcher = self._build()
            async with Client(adapter.build_server(), mode="auto") as client:
                result = await client.call_tool(
                    "menu.search_items",
                    {"query": "pizza", "business_id": "attacker-business"},
                )
                self.assertTrue(result.is_error)
                self.assertEqual(
                    result.structured_content["error"]["code"],
                    "VALIDATION_ERROR",
                )
                self.assertEqual(dispatcher.calls, [])

        asyncio.run(run())

    def test_missing_oauth_scope_is_denied_before_dispatch(self):
        async def run():
            adapter, dispatcher = self._build(oauth_scopes=frozenset())
            async with Client(adapter.build_server(), mode="auto") as client:
                result = await client.call_tool("menu.search_items", {"query": "pizza"})
                self.assertTrue(result.is_error)
                self.assertEqual(result.structured_content["error"]["code"], "OAUTH_SCOPE_DENIED")
                self.assertEqual(dispatcher.calls, [])
        asyncio.run(run())

    def test_authentication_failure_is_not_reported_as_retryable_internal_error(self):
        async def run():
            adapter, dispatcher = self._build()
            adapter._context_factory.resolve = lambda _ctx: (_ for _ in ()).throw(
                PermissionError("do not leak provider or session details")
            )
            async with Client(adapter.build_server(), mode="auto") as client:
                result = await client.call_tool("menu.search_items", {"query": "pizza"})
                self.assertTrue(result.is_error)
                error = result.structured_content["error"]
                self.assertEqual(error["code"], "AUTHENTICATION_REQUIRED")
                self.assertFalse(error["retryable"])
                self.assertNotIn("provider", error["message"])
                self.assertEqual(dispatcher.calls, [])
        asyncio.run(run())

    def test_canonical_schema_is_validated_before_dispatch(self):
        async def run():
            adapter, dispatcher = self._build()
            async with Client(adapter.build_server(), mode="auto") as client:
                result = await client.call_tool(
                    "menu.search_items",
                    {"query": 123},
                )
                self.assertTrue(result.is_error)
                self.assertEqual(
                    result.structured_content["error"]["code"],
                    "VALIDATION_ERROR",
                )
                self.assertEqual(dispatcher.calls, [])

        asyncio.run(run())

    def test_proposed_capability_is_not_published(self):
        async def run():
            adapter, _dispatcher = self._build(
                availability=Availability.PROPOSED
            )
            async with Client(adapter.build_server(), mode="auto") as client:
                listed = await client.list_tools()
                self.assertEqual(listed.tools, [])

        asyncio.run(run())

    def test_confirmation_only_tool_is_not_published_without_coordinator(self):
        async def run():
            adapter, dispatcher = self._build(availability=Availability.CONFIRMATION_ONLY)
            async with Client(adapter.build_server(), mode="auto") as client:
                listed = await client.list_tools()
                self.assertEqual(listed.tools, [])
            self.assertEqual(dispatcher.preflight_calls, [])
        asyncio.run(run())

    def test_confirmation_only_tool_returns_pending_without_running_handler(self):
        async def run():
            coordinator = _ConfirmationCoordinator()
            adapter, dispatcher = self._build(
                availability=Availability.CONFIRMATION_ONLY,
                confirmation_coordinator=coordinator,
            )
            with patch("mcp_sdk_spike.capability_adapter.transaction.atomic", return_value=nullcontext()):
                async with Client(adapter.build_server(), mode="auto") as client:
                    listed = await client.list_tools()
                    self.assertEqual([tool.name for tool in listed.tools], ["menu.search_items"])
                    self.assertIn("confirmation_url", listed.tools[0].output_schema["properties"])
                    self.assertEqual(
                        listed.tools[0].output_schema["properties"]["status"]["const"],
                        "confirmation_required",
                    )
                    result = await client.call_tool("menu.search_items", {"query": "pizza"})
            self.assertFalse(result.is_error)
            self.assertEqual(result.structured_content["status"], "confirmation_required")
            self.assertEqual(
                result.structured_content["confirmation_url"],
                "https://app.eathub.example/confirm/opaque-locator",
            )
            self.assertEqual(len(dispatcher.preflight_calls), 1)
            self.assertEqual(dispatcher.calls, [])
            self.assertEqual(len(dispatcher.pending_audits), 1)
            self.assertEqual(len(coordinator.calls), 1)
            self.assertEqual(coordinator.calls[0]["input_data"], {"query": "pizza"})
            self.assertEqual(coordinator.calls[0]["effect"], Effect.WRITE)
        asyncio.run(run())

    def test_confirmation_only_tool_checks_oauth_before_preflight(self):
        async def run():
            coordinator = _ConfirmationCoordinator()
            adapter, dispatcher = self._build(
                availability=Availability.CONFIRMATION_ONLY,
                oauth_scopes=frozenset(),
                confirmation_coordinator=coordinator,
            )
            with patch("mcp_sdk_spike.capability_adapter.transaction.atomic", return_value=nullcontext()):
                async with Client(adapter.build_server(), mode="auto") as client:
                    result = await client.call_tool("menu.search_items", {"query": "pizza"})
            self.assertTrue(result.is_error)
            self.assertEqual(result.structured_content["error"]["code"], "OAUTH_SCOPE_DENIED")
            self.assertEqual(dispatcher.preflight_calls, [])
            self.assertEqual(coordinator.calls, [])
        asyncio.run(run())

    def test_unknown_tool_is_not_dispatched(self):
        async def run():
            adapter, dispatcher = self._build()
            async with Client(adapter.build_server(), mode="auto") as client:
                result = await client.call_tool("menu.delete_everything", {})
                self.assertTrue(result.is_error)
                self.assertEqual(
                    result.structured_content["error"]["code"],
                    "CAPABILITY_NOT_PUBLISHED",
                )
                self.assertEqual(dispatcher.calls, [])

        asyncio.run(run())


if __name__ == "__main__":
    unittest.main()
